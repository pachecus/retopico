"""
Recolector de UruguayMilitaria. El foro es un subforo del sitio, el hilo un tema y
los mensajes los posts.

Los subforos se leen de `forum`: `external_id_f` es el `fid` —`29`, `f-29` o
`forum-29`— y `name_f` la ruta que devuelve el sitio, `Pasado / Ejercito Nacional`.

Es el diseño de GameOver con dos diferencias que obliga el sitio: las fechas sin
hora, que no se convierten en timestamps, y la bisección para ubicar la ventana
en los hilos largos, porque acá una página son 10 mensajes y no 250.
"""

from datetime import datetime

from .. import base
from .cliente import (
    RECIENTE,
    TRAMO_SIN_HORA,
    ClienteUruguayMilitaria,
    ErrorDeFuente,
    Fecha,
    Pagina,
    numero_de_foro,
)

# El `name_sm` que atiende, normalizado.
RED = "uruguaymilitaria"

# Hasta acá se camina desde la página 1: son 321 de los 402 hilos de 2019. Los
# de arriba concentran el 82 % de las páginas.
UMBRAL_BISECCION = 15


class AdaptadorUruguayMilitaria:
    """Traduce las dos vistas del foro a la interfaz del esqueleto."""

    def __init__(self, cliente: ClienteUruguayMilitaria, corrida: base.Corrida):
        self._cli = cliente
        self._corrida = corrida
        # Lo que dijo el catálogo: es lo que deja cerrar un hilo sin abrirlo.
        self._ultimo: dict[str, Fecha] = {}
        self._sin_abrir = 0
        self._inexistentes = 0
        self._biseccion = 0
        self._guardas_fallidas = 0
        self._vacios = 0
        self._sin_hora = 0

    def metricas(self) -> dict:
        return {
            "pedidos": self._cli.pedidos,
            "paginas_catalogo": self._cli.paginas_catalogo,
            "filas_descartadas": self._cli.filas_descartadas,
            "hilos_sin_abrir": self._sin_abrir,
            "hilos_inexistentes": self._inexistentes,
            "hilos_por_biseccion": self._biseccion,
            "guardas_fallidas": self._guardas_fallidas,
            "mensajes_vacios": self._vacios,
            "mensajes_sin_hora": self._sin_hora,
        }

    def resolver(self, foro: base.Foro) -> base.Foro | None:
        """Deja cacheada la página 1 del catálogo: no cuesta un pedido extra."""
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
        """El catálogo del subforo, con la revisión de cada hilo.

        `external_rev_t` es `respuestas:último`, como en GameOver. Si el último
        viene sin hora va `respuestas:reciente`: resolverlo contra el reloj
        correría la revisión de una corrida a la otra y el hilo se reabriría
        solo, y el conteo ya delata cualquier mensaje nuevo.

        No se saltea nada acá: `mensajes()` cierra en el acto lo que no puede
        tener nada, y así el hilo entra en la base con su revisión.
        """
        n = numero_de_foro(foro.external_id)
        try:
            for lote in self._cli.paginas_del_catalogo(n):
                for hilo in lote:
                    self._ultimo[hilo.id] = hilo.ultimo
                    marca = ("reciente" if hilo.ultimo is RECIENTE
                             else hilo.ultimo.isoformat())
                    yield base.Hilo(
                        external_id=hilo.id,
                        nombre=hilo.titulo,
                        revision=f"{hilo.respuestas}:{marca}",
                    )
                # Por `pedir_corte` y no dejando que el esqueleto lo note: una
                # caminata cortada no cubrió el foro.
                if self._corrida.vencido():
                    self._corrida.pedir_corte(
                        base.PlazoVencido(f"venció la franja recorriendo {foro.nombre}"))
                    return
        except ErrorDeFuente as e:
            self._corrida.log.warning("catalogo_cortado", foro=foro.nombre, error=str(e))
            self._corrida.pedir_corte(base.RecolectorInterrumpido(str(e)))

    def mensajes(self, hilo: base.Hilo, ventana: tuple[datetime, datetime]):
        """Los posts del hilo que caen en la ventana.

        Uno cuyo último mensaje es anterior a la ventana se cierra sin abrirlo:
        `completo` significa que no queda nada por traer **para esta ventana**.
        """
        inicio, fin = ventana
        ultimo = self._ultimo.get(hilo.external_id)
        if isinstance(ultimo, datetime) and ultimo < inicio:
            self._sin_abrir += 1
            return [], True

        t = hilo.external_id
        mensajes: list[tuple[str, datetime]] = []
        completo = True
        numero = 1

        try:
            primera = self._cli.pagina_de_hilo(t, 1)
            if primera is None:
                self._inexistentes += 1
                return [], True
            ultima = self._cli.ultima_pagina(primera)

            ubicada = self._ubicar(t, primera, ultima, inicio)
            if ubicada is None:
                return [], False
            numero, pagina = ubicada

            while True:
                if pagina is None:
                    # Dentro del rango que declaró el propio hilo, una página que
                    # falta no es el final: es que algo cambió abajo.
                    return mensajes, False

                posts, fallos, vacios = self._cli.posts(pagina)
                self._vacios += vacios
                if fallos:
                    completo = False
                    self._corrida.log.warning("fechas_ilegibles", hilo=t,
                                              pagina=numero, cantidad=fallos)
                if not (posts or fallos or vacios):
                    # Un hilo no tiene páginas vacías. Si `div.post` dejó de
                    # matchear, darla por buena haría que el sitio entero deje de
                    # bajarse informando éxito.
                    self._corrida.log.warning("pagina_sin_posts", hilo=t, pagina=numero)
                    return mensajes, False

                if posts and self._posterior(posts[0][1], fin, pagina):
                    break
                for texto, momento in posts:
                    if momento is RECIENTE:
                        # Mañana dice `Ayer, HH:MM` y entra exacto.
                        if not self._posterior(momento, fin, pagina):
                            self._sin_hora += 1
                            completo = False
                    elif inicio <= momento < fin:
                        mensajes.append((texto, momento))

                numero += 1
                if numero > ultima:
                    break
                if self._corrida.vencido():
                    return mensajes, False
                pagina = self._cli.pagina_de_hilo(t, numero)
        except ErrorDeFuente as e:
            self._corrida.log.warning("hilo_cortado", hilo=t, pagina=numero, error=str(e))
            return mensajes, False

        return mensajes, completo

    def _ubicar(self, t: str, primera: Pagina, ultima: int, inicio: datetime
                ) -> tuple[int, Pagina | None] | None:
        """`(número, página)` de la primera que puede tener mensajes de la
        ventana, o `None` si venció la franja buscándola.

        Arriba de `UMBRAL_BISECCION` se bisecta: caminar desde la 1 cuesta más
        cuanto más avanza la ventana. Apoya en que las fechas sean monótonas
        entre páginas —validado por muestreo en los 8 hilos más largos—, y de ahí
        la guarda: perder mensajes en silencio es peor que gastar pedidos.
        """
        if ultima <= UMBRAL_BISECCION or self._alcanza(primera, inicio):
            return 1, primera

        vistas: dict[int, Pagina | None] = {1: primera}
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
            self._guardas_fallidas += 1
            self._corrida.log.warning("guarda_biseccion", hilo=t, pagina=bajo)
            return 1, primera

        self._biseccion += 1
        return bajo, (vistas[bajo] if bajo in vistas
                      else self._cli.pagina_de_hilo(t, bajo))

    def _alcanza(self, pagina: Pagina, inicio: datetime) -> bool:
        """Si la página tiene algo que no es anterior a la ventana. Sin fechas
        legibles cuenta que sí: equivocarse para ese lado cuesta pedidos, no
        mensajes."""
        fechas = self._cli.fechas(pagina)
        return not fechas or any(f is RECIENTE or f >= inicio for f in fechas)

    @staticmethod
    def _posterior(momento: Fecha, fin: datetime, pagina: Pagina) -> bool:
        """Si el mensaje es con seguridad posterior a la ventana. Uno sin hora lo
        es sólo si la ventana cerró antes del tramo sin hora."""
        if momento is RECIENTE:
            return fin <= pagina.ahora - TRAMO_SIN_HORA
        return momento >= fin


def ejecutar(session, id_sm: int, log, plazo: datetime | None = None) -> None:
    """Punto de entrada del orquestador.

    Sin cuota que se agote, un INTERRUPTED es que no alcanzó la franja; el reset
    de las 00:30 lo devuelve a READY para seguir donde quedó.
    """
    def armar(corrida: base.Corrida) -> AdaptadorUruguayMilitaria:
        return AdaptadorUruguayMilitaria(ClienteUruguayMilitaria(log), corrida)

    base.correr(session, id_sm, log, plazo, armar)
