"""
Recolector de GameOver Uruguay. El foro es un subforo del sitio, el hilo un tema y
los mensajes los posts.

Los subforos se leen de `forum`: `external_id_f` es el número con el que se
arman las URLs —`76` o `f-76`, las dos formas valen— y `name_f` el nombre que
devuelve el sitio. Agregar un subforo es insertar una fila, no tocar código.

A diferencia de YouTube no hay cuota ni API keys: lo único que puede interrumpir
una corrida es que se acabe la franja.
"""

from datetime import datetime

from .. import base
from .cliente import ClienteGameOver, ErrorDeFuente, numero_de_foro

# El `name_sm` que atiende, tal como está escrito en `social_media` (id_sm=2).
# El despacho sale de acá y no del `service_s` del schedule.
RED = "gameover uruguay"


class AdaptadorGameOver:
    """Traduce las dos vistas del foro a la interfaz del esqueleto."""

    def __init__(self, cliente: ClienteGameOver, corrida: base.Corrida):
        self._cli = cliente
        self._corrida = corrida
        # `{external_id: (creado, último post)}` de lo que dijo el catálogo. Es
        # lo que después deja cerrar un hilo sin abrirlo.
        self._rango: dict[str, tuple[datetime, datetime]] = {}
        self._sin_abrir = 0

    def metricas(self) -> dict:
        return {
            "pedidos": self._cli.pedidos,
            "paginas_catalogo": self._cli.paginas_catalogo,
            "hilos_sin_abrir": self._sin_abrir,
        }

    def resolver(self, foro: base.Foro) -> base.Foro | None:
        """Confirma el subforo y devuelve su nombre actual.

        Deja cacheada la primera página del catálogo, que `hilos()` necesita
        entera: resolver no cuesta una request extra.
        """
        n = numero_de_foro(foro.external_id)
        if n is None:
            self._corrida.log.warning("foro_id_invalido", id=foro.external_id)
            return None
        try:
            nombre = self._cli.foro(n)
        except ErrorDeFuente as e:
            self._corrida.log.warning("foro_error", id=foro.external_id, error=str(e))
            return None
        return None if nombre is None else foro._replace(nombre=nombre)

    def hilos(self, foro: base.Foro):
        """El catálogo del subforo, de a 200 hilos, con la revisión de cada uno.

        `external_rev_t` es `respuestas:último post`. Ninguna de las dos sola
        alcanza: el conteo no se mueve si borran un post y agregan otro, y la
        fecha no se mueve si dos caen en el mismo minuto, que es la resolución
        que da la fuente. Es opaca, se compara por igualdad, así que concatenar
        no le molesta a nadie.

        **No se saltea ningún hilo acá**, ni los creados después de la ventana:
        se emiten todos y `mensajes()` cierra en el acto los que no pueden tener
        nada adentro. Así el hilo entra en la base con su `date_t` y su revisión,
        y la corrida siguiente ni lo mira.
        """
        n = numero_de_foro(foro.external_id)
        try:
            for lote in self._cli.paginas_del_catalogo(n):
                for hilo in lote:
                    self._rango[hilo.id] = (hilo.creado, hilo.ultimo)
                    yield base.Hilo(
                        external_id=hilo.id,
                        nombre=hilo.titulo,
                        fecha=hilo.creado,
                        revision=f"{hilo.respuestas}:{hilo.ultimo.isoformat()}",
                    )
                # Antes de pagar la página siguiente. Va por `pedir_corte` y no
                # dejando que el esqueleto lo note después: una caminata cortada
                # a mitad no cubrió el foro, y sin esto quedaría marcado como si
                # sí.
                if self._corrida.vencido():
                    self._corrida.pedir_corte(
                        base.PlazoVencido(f"venció la franja recorriendo {foro.nombre}"))
                    return
        except ErrorDeFuente as e:
            self._corrida.log.warning("catalogo_cortado", foro=foro.nombre, error=str(e))
            self._corrida.pedir_corte(base.RecolectorInterrumpido(str(e)))

    def mensajes(self, hilo: base.Hilo, ventana: tuple[datetime, datetime]):
        """Los posts en rango del hilo, recorriéndolo desde la página 1.

        Si el catálogo ya dijo que el último post es anterior a la ventana, o que
        el hilo se creó después, no se pide nada: `completo=True` significa que
        no queda nada por traer **para esta ventana**, y de los dos casos eso es
        cierto.

        Los posts de un hilo son cronológicos, así que la caminata corta en la
        primera página que ya pasó el fin de la ventana.
        """
        inicio, fin = ventana
        creado, ultimo = self._rango.get(hilo.external_id, (None, None))
        if creado is not None and (ultimo < inicio or creado >= fin):
            self._sin_abrir += 1
            return [], True

        mensajes: list[tuple[str, datetime]] = []
        completo = True
        pagina, ultima = 1, None

        try:
            while ultima is None or pagina <= ultima:
                soup = self._cli.pagina_de_hilo(hilo.external_id, pagina)
                if soup is None:
                    # Dentro del rango que declaró el propio hilo, una página
                    # vacía no es el final: es que algo cambió abajo.
                    return mensajes, False
                if ultima is None:
                    ultima = self._cli.ultima_pagina(soup, hilo.external_id)

                posts, fallos = self._cli.posts(soup)
                if fallos:
                    completo = False
                    self._corrida.log.warning(
                        "fechas_ilegibles", hilo=hilo.external_id,
                        pagina=pagina, cantidad=fallos)
                if posts:
                    if posts[0][1] >= fin:
                        break
                    mensajes.extend((t, f) for t, f in posts if inicio <= f < fin)
                elif not fallos:
                    # Un hilo siempre tiene su post de apertura, así que una
                    # página 1 sin ninguno no es el final: es que `div.post`
                    # dejó de matchear. Darla por completa haría que el sitio
                    # entero deje de bajarse informando éxito —foros cubiertos,
                    # cero errores, cero mensajes— y eso no se nota.
                    if pagina == 1:
                        self._corrida.log.warning("hilo_sin_posts",
                                                  hilo=hilo.external_id)
                        return mensajes, False
                    break

                pagina += 1
                # Devolver lo que se lleva en vez de perderlo. El esqueleto lo
                # guarda y recién en el hilo siguiente levanta el plazo.
                if pagina <= ultima and self._corrida.vencido():
                    return mensajes, False
        except ErrorDeFuente as e:
            self._corrida.log.warning("hilo_cortado", hilo=hilo.external_id,
                                      pagina=pagina, error=str(e))
            return mensajes, False

        return mensajes, completo


def ejecutar(session, id_sm: int, log, plazo: datetime | None = None) -> None:
    """Punto de entrada que llama el orquestador.

    Sin cuota que se agote, lo normal es cerrar en FINISHED. Un INTERRUPTED acá
    significa que la franja no alcanzó, y el reset de las 00:30 lo devuelve a
    READY para seguir donde quedó.
    """
    def armar(corrida: base.Corrida) -> AdaptadorGameOver:
        return AdaptadorGameOver(ClienteGameOver(log), corrida)

    base.correr(session, id_sm, log, plazo, armar)
