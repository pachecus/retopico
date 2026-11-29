"""
Recolector de Reddit. El foro es un subreddit, el hilo un post y los mensajes los
comentarios más el cuerpo del post.

**No usa `recorrer()`**: los comentarios llegan ordenados por fecha, con los de
un mismo hilo desparramados a lo largo del año, así que hay que juntarlos en
memoria antes de poder guardar ninguno. `ejecutar` le pasa su propio recorrido a
`base.correr` y hereda el contrato de las tres salidas.
"""

from datetime import datetime

from .. import base
from ...db_manager import crud
from .cliente import Cliente, Post
from .cliente_api import ClienteApi
from .cliente_dump import ClienteDump

RED = "reddit"

# `thread.name_t` es VARCHAR(200) y los títulos de Reddit llegan a 300. Con
# MariaDB en modo estricto, uno solo tira la corrida.
TITULO_MAX = 200


class AdaptadorReddit:
    """Junta un subreddit entero en memoria y después lo guarda hilo por hilo."""

    def __init__(self, cliente: Cliente, corrida: base.Corrida):
        self._cli = cliente
        self._corrida = corrida
        self._duplicados = 0
        self._sin_post = 0
        self._truncados = 0

    def metricas(self) -> dict:
        propias = {
            "comentarios_repetidos": self._duplicados,
            "hilos_sin_post": self._sin_post,
            "titulos_truncados": self._truncados,
        }
        fuente = self._cli.metricas() if hasattr(self._cli, "metricas") else {}
        return {**propias, **fuente}

    def resolver(self, foro: base.Foro) -> base.Foro | None:
        nombre = self._cli.subreddit(foro.external_id)
        return None if nombre is None else foro._replace(nombre=nombre)

    # ── Lectura ──────────────────────────────────────────────────────────────

    def recolectar(self, foro: base.Foro) -> dict[str, tuple[Post | None, list]]:
        """`{post_id: (post, mensajes)}` con todo el subreddit en la ventana.

        Hasta terminar de leer el año no se sabe si un hilo tiene algo más, así
        que no se puede guardar nada antes. Son ~100 MB para 2019 de r/uruguay, y
        el shard por foro los acota.
        """
        ventana = self._corrida.ventana
        posts: dict[str, Post] = {}
        mensajes: dict[str, list] = {}

        # El cuerpo del post es un mensaje más. Si el hilo se abrió antes de la
        # ventana, su fecha queda afuera y lo descarta `insertar_mensajes`.
        for post in self._vigilando(self._cli.posts(foro.external_id, ventana),
                                    foro, "leyendo los posts"):
            posts[post.id] = post
            mensajes.setdefault(post.id, [])
            if post.selftext:
                mensajes[post.id].append((post.selftext, post.fecha))

        # Dedup por id dentro de la corrida; el id nunca se guarda. Protege del
        # cursor de la API, que puede repetir un comentario si dos caen en el
        # mismo segundo: `insertar_mensajes` los tomaría por dos personas
        # distintas escribiendo lo mismo, que es el caso que su `Counter` respeta.
        vistos: set[str] = set()
        for c in self._vigilando(self._cli.comentarios(foro.external_id, ventana),
                                 foro, "leyendo los comentarios"):
            if c.id in vistos:
                self._duplicados += 1
                continue
            vistos.add(c.id)
            mensajes.setdefault(c.post_id, []).append((c.texto, c.fecha))

        self._completar_posts(posts, mensajes)
        return {pid: (posts.get(pid), msgs) for pid, msgs in mensajes.items()}

    def _completar_posts(self, posts: dict, mensajes: dict) -> None:
        """Los hilos abiertos antes de la ventana que igual recibieron
        comentarios adentro: no vienen en `posts()` y sin su título no se pueden
        crear. Son el 4% en 2019."""
        faltantes = [pid for pid in mensajes if pid not in posts]
        if not faltantes:
            return
        for post in self._cli.posts_por_id(faltantes):
            posts[post.id] = post
        todavia = sum(1 for pid in faltantes if pid not in posts)
        if todavia:
            self._corrida.log.warning("hilos_sin_post", cantidad=todavia)

    def _vigilando(self, filas, foro: base.Foro, etapa: str):
        """Controla el plazo durante la pasada, que por la API es media hora.

        **Si vence, el foro se abandona sin guardar nada**: los comentarios
        vienen por fecha, así que no hay forma de saber qué hilo quedó entero y
        guardar a medias sería marcarlos completos sin serlo. Se pierde la
        lectura, no la marca.
        """
        for n, fila in enumerate(filas):
            if n % 1000 == 0 and self._corrida.vencido():
                raise base.PlazoVencido(f"venció la franja {etapa} de {foro.nombre}")
            yield fila

    # ── Escritura ────────────────────────────────────────────────────────────

    def guardar_foro(self, foro: base.Foro, grupos: dict) -> None:
        """Guarda hilo por hilo, siempre con `completo=True`: acá eso es cierto
        por construcción, porque el grupo *es* el hilo entero para esta ventana.
        Lo que puede quedar a medias es el foro."""
        conocidos = crud.hilos_del_foro(self._corrida.session, foro.id_f)

        try:
            for post_id, (post, mensajes) in grupos.items():
                self._corrida.controlar_plazo()
                self._corrida.stats["hilos_vistos"] += 1

                revision = self._revision(mensajes)
                id_t, marca, guardada = conocidos.get(post_id, (None, None, None))

                if id_t is None:
                    id_t = crud.crear_hilo(self._corrida.session, foro.id_f, post_id,
                                           self._titulo(post, post_id),
                                           post.fecha if post else None)
                    self._corrida.session.commit()
                elif self._corrida.al_dia(marca, guardada, revision):
                    self._corrida.stats["hilos_salteados"] += 1
                    continue

                self._corrida.guardar(id_t, mensajes, True, revision,
                                      foro=foro.nombre, hilo=post_id)
        except base.RecolectorInterrumpido:
            # La marca no avanzaría igual, pero el foro se cortaría sin dejar
            # rastro en el log.
            self._corrida.cerrar_foro(foro.id_f, False, foro=foro.nombre)
            raise

        self._corrida.cerrar_foro(foro.id_f, True, foro=foro.nombre)

    def _titulo(self, post: Post | None, post_id: str) -> str:
        """Sin post se usa el id: feo, pero perder sus mensajes sería peor."""
        if post is None:
            self._sin_post += 1
            return post_id
        if len(post.titulo) > TITULO_MAX:
            self._truncados += 1
            return post.titulo[:TITULO_MAX]
        return post.titulo or post_id

    @staticmethod
    def _revision(mensajes: list) -> str:
        """`cantidad:último`, como GameOver. Ninguna de las dos sola alcanza: el
        conteo no se mueve si borran uno y entra otro, la fecha no se mueve si
        dos caen en el mismo segundo.

        Se calcula de lo bajado y no del `num_comments` del post, que quedó
        congelado en la captura y miente por debajo en un tercio de los casos.
        """
        if not mensajes:
            return "0:"
        return f"{len(mensajes)}:{max(f for _, f in mensajes).isoformat()}"


def _caminar(corrida: base.Corrida, id_sm: int, adaptador: AdaptadorReddit) -> None:
    """Lo que en las otras redes hace `recorrer()`."""
    for fila in crud.foros_a_recorrer(corrida.session, id_sm):
        if not fila.external_id_f:
            corrida.log.warning("foro_sin_id", foro=fila.name_f)
            continue

        corrida.controlar_plazo()
        foro = base.Foro(fila.id_f, fila.external_id_f, fila.name_f)
        info = adaptador.resolver(foro)
        if info is None:
            corrida.log.warning("foro_sin_resolver", id=foro.external_id)
            continue

        if info.nombre != fila.name_f:
            crud.renombrar_foro(corrida.session, fila.id_f, info.nombre)
            corrida.session.commit()

        corrida.stats["foros"] += 1
        foro = foro._replace(nombre=info.nombre)
        adaptador.guardar_foro(foro, adaptador.recolectar(foro))

    # Si el último foro cortó, el bucle termina sin pasar por `controlar_plazo`
    # y la corrida cerraría como completa.
    corrida.controlar_plazo()


def elegir_cliente(anio: int, log) -> Cliente:
    """Un año cerrado sale del dump, el año en curso de la API.

    Contra el reloj y no contra un año fijo, que vencería el 1 de enero.
    """
    api = ClienteApi(log)
    if anio >= datetime.now().year:
        log.info("fuente", modo="api", anio=anio)
        return api
    log.info("fuente", modo="dump", anio=anio)
    return ClienteDump(anio, log, api=api)


def ejecutar(session, id_sm: int, log, plazo: datetime | None = None,
             armar_cliente=None) -> None:
    """Punto de entrada del orquestador. `armar_cliente` es para las pruebas;
    en producción lo elige `elegir_cliente`."""
    def armar(corrida: base.Corrida) -> AdaptadorReddit:
        cliente = (armar_cliente(corrida) if armar_cliente
                   else elegir_cliente(corrida.ventana[0].year, log))
        return AdaptadorReddit(cliente, corrida)

    base.correr(session, id_sm, log, plazo, armar, caminar=_caminar)
