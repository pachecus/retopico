"""
Recolector de ForoBolso. El foro es una categoría del sitio, el hilo un tema y los
mensajes los posts.

Las categorías se leen de `forum`: `external_id_f` es el `cid` —`25`, `c-25` o
`cid=25`— y `name_f` el nombre que devuelve la API. Agregar una categoría es
insertar una fila, no tocar código.

Es el diseño de GameOver con la bisección de UruguayMilitaria. Lo único que
puede interrumpir una corrida es que se acabe la franja.
"""

from datetime import datetime

from .. import base
from .cliente import ClienteForoBolso, ErrorDeFuente, numero_de_categoria

# El `name_sm` que atiende, tal como está escrito en `social_media` (id_sm=1).
RED = "forobolso"

# Hasta acá se camina desde la página 1: bisecar cuesta unos log2(páginas)
# pedidos, y abajo de este número no se gana nada.
UMBRAL_BISECCION = 10


class AdaptadorForoBolso:
    """Traduce las dos vistas del foro a la interfaz del esqueleto."""

    def __init__(self, cliente: ClienteForoBolso, corrida: base.Corrida):
        self._cli = cliente
        self._corrida = corrida
        # `{external_id: (posts, creado, último)}` de lo que dijo el catálogo. Es
        # lo que después deja cerrar un hilo sin abrirlo.
        self._rango: dict[str, tuple[int, datetime | None, datetime | None]] = {}
        self._sin_abrir = 0
        self._inexistentes = 0
        self._biseccion = 0
        self._guardas_fallidas = 0
        self._borrados = 0
        self._vacios = 0
        self._sin_fecha = 0

    def metricas(self) -> dict:
        return {
            "pedidos": self._cli.pedidos,
            "paginas_catalogo": self._cli.paginas_catalogo,
            "reintentos": self._cli.reintentos,
            "hilos_sin_abrir": self._sin_abrir,
            "hilos_inexistentes": self._inexistentes,
            "hilos_por_biseccion": self._biseccion,
            "guardas_fallidas": self._guardas_fallidas,
            "mensajes_borrados": self._borrados,
            "mensajes_vacios": self._vacios,
            "mensajes_sin_fecha": self._sin_fecha,
        }

    def resolver(self, foro: base.Foro) -> base.Foro | None:
        """Confirma la categoría y devuelve su nombre actual.

        Deja cacheada la primera página del catálogo: resolver no cuesta un
        pedido extra.
        """
        n = numero_de_categoria(foro.external_id)
        if n is None:
            self._corrida.log.warning("foro_id_invalido", id=foro.external_id)
            return None
        try:
            nombre = self._cli.categoria(n)
        except ErrorDeFuente as e:
            self._corrida.log.warning("foro_error", id=foro.external_id,
                                      error=str(e))
            return None
        return None if nombre is None else foro._replace(nombre=nombre)

    def hilos(self, foro: base.Foro):
        """El catálogo de la categoría, de a 20 hilos, con la revisión de cada uno.

        `external_rev_t` es `posts:último post`. Ninguna de las dos sola alcanza:
        el conteo no se mueve si borran un post y agregan otro, y la fecha no se
        mueve si dos caen en el mismo segundo.

        **No se saltea ningún hilo acá**: se emiten todos y `mensajes()` cierra
        en el acto los que no pueden tener nada adentro, así entran a la base con
        su revisión y la corrida siguiente ni los mira.
        """
        n = numero_de_categoria(foro.external_id)
        try:
            for lote in self._cli.paginas_del_catalogo(n):
                for hilo in lote:
                    self._rango[hilo.id] = (hilo.posts, hilo.creado, hilo.ultimo)
                    ultimo = hilo.ultimo.isoformat() if hilo.ultimo else ""
                    yield base.Hilo(
                        external_id=hilo.id,
                        nombre=hilo.titulo,
                        fecha=hilo.creado,
                        revision=f"{hilo.posts}:{ultimo}",
                    )
                # Antes de pagar la página siguiente, y por `pedir_corte`: una
                # caminata cortada a mitad no cubrió el foro, y sin esto quedaría
                # marcado como si sí.
                if self._corrida.vencido():
                    self._corrida.pedir_corte(
                        base.PlazoVencido(
                            f"venció la franja recorriendo {foro.nombre}"))
                    return
        except ErrorDeFuente as e:
            self._corrida.log.warning("catalogo_cortado", foro=foro.nombre,
                                      error=str(e))
            self._corrida.pedir_corte(base.RecolectorInterrumpido(str(e)))

    def mensajes(self, hilo: base.Hilo, ventana: tuple[datetime, datetime]):
        """Los posts en rango del hilo.

        Si el catálogo ya dijo que no puede haber nada adentro, no se pide nada:
        `completo=True` significa que no queda nada por traer **para esta
        ventana**.

        Los posts son cronológicos, así que la caminata corta en la primera
        página que ya pasó el fin de la ventana.
        """
        inicio, fin = ventana
        posteos, creado, ultimo = self._rango.get(hilo.external_id,
                                                  (None, None, None))
        # Un hilo sin un solo post existe —lo deja el borrado del mensaje de
        # apertura— y abrirlo da una página vacía, que es la señal de que algo se
        # rompió: quedaría incompleto y se reintentaría en todas las corridas.
        if posteos == 0:
            self._sin_abrir += 1
            return [], True
        if ultimo is not None and ultimo < inicio:
            self._sin_abrir += 1
            return [], True
        if creado is not None and creado >= fin:
            self._sin_abrir += 1
            return [], True

        t = hilo.external_id
        mensajes: list[tuple[str, datetime]] = []
        completo = True
        numero = 1

        try:
            primera = self._cli.pagina_de_hilo(t, 1)
            if primera is None:
                # Borrado o inexistente. No queda nada por traer y reintentarlo
                # en cada corrida no lo va a resucitar.
                self._inexistentes += 1
                return [], True

            ultima = self._cli.ultima_pagina(primera.get("postcount"))

            ubicada = self._ubicar(t, primera, ultima, inicio)
            if ubicada is None:
                return [], False
            numero, datos = ubicada

            while True:
                if datos is None:
                    # Dentro del rango que declaró el propio hilo, una página que
                    # falta no es el final: es que algo cambió abajo.
                    return mensajes, False

                posts, borrados, vacios, sin_fecha = self._cli.posts(datos)
                self._borrados += borrados
                self._vacios += vacios
                self._sin_fecha += sin_fecha
                if sin_fecha:
                    # El hilo se rehace entero. Reintentarlo cuesta pedidos; un
                    # mensaje perdido no se nota nunca.
                    completo = False
                    self._corrida.log.warning("fechas_ilegibles", hilo=t,
                                              pagina=numero, cantidad=sin_fecha)

                if not (posts or borrados or vacios or sin_fecha):
                    # Dentro de su propio rango, un hilo no tiene páginas vacías.
                    # Darla por buena haría que el foro entero deje de bajarse
                    # informando éxito, y eso no se nota.
                    self._corrida.log.warning("pagina_sin_posts", hilo=t,
                                              pagina=numero)
                    return mensajes, False

                if posts and posts[0][1] >= fin:
                    break
                mensajes.extend((x, f) for x, f in posts if inicio <= f < fin)

                numero += 1
                if numero > ultima:
                    break
                # Devolver lo que se lleva en vez de perderlo. El esqueleto lo
                # guarda y recién en el hilo siguiente levanta el plazo.
                if self._corrida.vencido():
                    return mensajes, False
                datos = self._cli.pagina_de_hilo(t, numero)
        except ErrorDeFuente as e:
            self._corrida.log.warning("hilo_cortado", hilo=t, pagina=numero,
                                      error=str(e))
            return mensajes, False

        return mensajes, completo

    def _ubicar(self, t: str, primera: dict, ultima: int, inicio: datetime
                ) -> tuple[int, dict | None] | None:
        """`(número, página)` de la primera que puede tener mensajes de la
        ventana, o `None` si venció la franja buscándola.

        Arriba de `UMBRAL_BISECCION` se bisecta: caminar desde la 1 cuesta más
        cuanto más avanza la ventana, y el hilo más largo son 390 páginas. Apoya
        en que las fechas sean crecientes, que es lo que la fuente declara en
        `topicPostSort` y se verificó bajando un hilo entero.
        """
        if ultima <= UMBRAL_BISECCION or self._alcanza(primera, inicio):
            return 1, primera

        vistas: dict[int, dict | None] = {1: primera}
        bajo, alto = 2, ultima      # invariante: la página `bajo - 1` no alcanza
        while bajo < alto:
            if self._corrida.vencido():
                return None
            medio = (bajo + alto) // 2
            vistas[medio] = self._cli.pagina_de_hilo(t, medio)
            if vistas[medio] is None:
                return 1, primera
            if self._alcanza(vistas[medio], inicio):
                alto = medio
            else:
                bajo = medio + 1

        anterior = (vistas[bajo - 1] if bajo - 1 in vistas
                    else self._cli.pagina_de_hilo(t, bajo - 1))
        if anterior is None or self._alcanza(anterior, inicio):
            # La bisección se apoya en un orden que la fuente dejó de cumplir.
            # Gastar pedidos es más barato que perder mensajes en silencio.
            self._guardas_fallidas += 1
            self._corrida.log.warning("guarda_biseccion", hilo=t, pagina=bajo)
            return 1, primera

        self._biseccion += 1
        return bajo, (vistas[bajo] if bajo in vistas
                      else self._cli.pagina_de_hilo(t, bajo))

    def _alcanza(self, pagina: dict, inicio: datetime) -> bool:
        """Si la página tiene algo que no es anterior a la ventana. Sin fechas
        legibles cuenta que sí: equivocarse para ese lado cuesta pedidos, no
        mensajes."""
        fechas = self._cli.fechas(pagina)
        return not fechas or fechas[-1] >= inicio


def ejecutar(session, id_sm: int, log, plazo: datetime | None = None) -> None:
    """Punto de entrada que llama el orquestador.

    Sin cuota que se agote, lo normal es cerrar en FINISHED. Un INTERRUPTED acá
    significa que la franja no alcanzó, y el reset de las 00:30 lo devuelve a
    READY para seguir donde quedó.
    """
    def armar(corrida: base.Corrida) -> AdaptadorForoBolso:
        return AdaptadorForoBolso(ClienteForoBolso(log), corrida)

    base.correr(session, id_sm, log, plazo, armar)
