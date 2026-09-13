"""
Scraper de X. El foro es una cuenta, el hilo un tweet de esa cuenta y los
mensajes las respuestas a ese tweet.

Las cuentas se leen de `forum`: `external_id_f` es el handle —`elpaisuy`,
`@elpaisuy`, `x.com/elpaisuy`— y `name_f` el nombre que devuelve la fuente.

**Usa `recorrer()`.** La forma es la misma que la de YouTube: un catálogo de
ítems publicados y las reacciones a cada uno. Y como en YouTube, el catálogo
dice cuántas reacciones tiene cada ítem sin abrirlo, así que saltear lo ya
bajado no cuesta un solo pedido extra.

El tweet raíz **no es un mensaje**: es publicación de la cuenta, y va como
nombre del hilo, igual que el título de un video no es un comentario.
"""

import re
from datetime import datetime

from .. import base
from .cliente import Cliente, ErrorDeFuente, limpiar

# El `name_sm` que atiende, normalizado. Tiene que coincidir con la fila de
# `social_media`, que se crea al dar de alta la red.
RED = "x"

# `thread.name_t` es VARCHAR(200) y un tweet largo llega a 25.000 caracteres.
TITULO_MAX = 200

# Cada cuántas respuestas se mira el reloj dentro de un hilo. Entre hilos lo
# controla `recorrer()`; esto es para el tweet que se hizo viral.
CADA = 200

_HANDLE = re.compile(r"(?:https?://)?(?:www\.)?(?:x|twitter)\.com/|@")


def handle_de(external_id: str) -> str | None:
    """Acepta `elpaisuy`, `@elpaisuy` y `x.com/elpaisuy`: lo escribe una persona
    en «Corpus y foros» y va a escribirlo de las tres formas."""
    limpio = _HANDLE.sub("", (external_id or "").strip()).strip("/")
    return limpio if re.fullmatch(r"[A-Za-z0-9_]{1,15}", limpio) else None


class AdaptadorX:
    """Traduce las dos vistas de X a la interfaz del esqueleto."""

    def __init__(self, cliente: Cliente, corrida: base.Corrida):
        self._cli = cliente
        self._corrida = corrida
        self._sin_respuestas = 0
        self._duplicadas = 0
        self._vacias = 0
        self._truncados = 0

    def metricas(self) -> dict:
        propias = {
            "hilos_sin_respuestas": self._sin_respuestas,
            "respuestas_repetidas": self._duplicadas,
            "respuestas_vacias": self._vacias,
            "titulos_truncados": self._truncados,
        }
        fuente = self._cli.metricas() if hasattr(self._cli, "metricas") else {}
        return {**propias, **fuente}

    def resolver(self, foro: base.Foro) -> base.Foro | None:
        handle = handle_de(foro.external_id)
        if handle is None:
            self._corrida.log.warning("handle_invalido", id=foro.external_id)
            return None
        try:
            nombre = self._cli.cuenta(handle)
        except ErrorDeFuente as e:
            self._corrida.log.warning("cuenta_sin_resolver", handle=handle,
                                      error=str(e))
            return None
        return None if nombre is None else foro._replace(nombre=nombre)

    def hilos(self, foro: base.Foro):
        """Los tweets de la cuenta dentro de la ventana.

        `external_rev_t` es el conteo de respuestas que declara la fuente. Con
        eso alcanza: si nadie contestó nada nuevo, el hilo está al día. No hace
        falta sumarle la fecha del último como en GameOver, porque acá una
        respuesta borrada y otra nueva **sí** mueven el conteo — X lo recalcula,
        no lo acumula.

        No se saltea nada acá: `mensajes()` cierra en el acto lo que no tiene
        respuestas, y así el hilo entra a la base con su revisión.
        """
        handle = handle_de(foro.external_id)
        try:
            for pub in self._cli.publicaciones(handle, self._corrida.ventana):
                titulo = limpiar(pub.texto)
                if len(titulo) > TITULO_MAX:
                    self._truncados += 1
                yield base.Hilo(
                    external_id=pub.id,
                    nombre=titulo[:TITULO_MAX] or pub.id,
                    fecha=pub.fecha,
                    revision=str(pub.respuestas),
                )
                if self._corrida.vencido():
                    # Por `pedir_corte` y no dejando que el esqueleto lo note:
                    # un catálogo cortado no cubrió el foro.
                    self._corrida.pedir_corte(base.PlazoVencido(
                        f"venció la franja recorriendo {foro.nombre}"))
                    return
        except ErrorDeFuente as e:
            self._corrida.log.warning("catalogo_cortado", foro=foro.nombre,
                                      error=str(e))
            self._corrida.pedir_corte(base.ScraperInterrumpido(str(e)))

    def mensajes(self, hilo: base.Hilo, ventana: tuple[datetime, datetime]):
        """Las respuestas al tweet.

        Un hilo que la fuente declara sin respuestas se cierra **sin pedir
        nada**: es el equivalente del video sin comentarios, y es lo que hace
        que la mayor parte del catálogo salga gratis.

        La deduplicación por id es dentro de la corrida y el id nunca se guarda:
        la fuente pagina, y si la conversación se mueve entre páginas una
        respuesta puede venir dos veces. Sin esto `insertar_mensajes` las
        tomaría por dos personas escribiendo lo mismo, que es el caso que su
        `Counter` respeta a propósito.
        """
        if hilo.revision == "0":
            self._sin_respuestas += 1
            return [], True

        vistas: set[str] = set()
        mensajes: list[tuple[str, datetime]] = []
        try:
            for resp in self._cli.respuestas(hilo.external_id):
                if resp.id in vistas:
                    self._duplicadas += 1
                    continue
                vistas.add(resp.id)

                texto = limpiar(resp.texto)
                if not texto:
                    # Era sólo una mención, una imagen o un emoji suelto.
                    self._vacias += 1
                    continue
                mensajes.append((texto, resp.fecha))

                if len(vistas) % CADA == 0 and self._corrida.vencido():
                    return mensajes, False
        except ErrorDeFuente as e:
            self._corrida.log.warning("hilo_cortado", hilo=hilo.external_id,
                                      error=str(e))
            return mensajes, False

        return mensajes, True


def ejecutar(session, id_sm: int, log, plazo: datetime | None = None,
             armar_cliente=None) -> None:
    """Punto de entrada del orquestador.

    `armar_cliente` es para las pruebas. Sin cuota propia que se agote, un
    INTERRUPTED es que no alcanzó la franja o que X cortó por límite de uso; el
    reset de las 00:30 lo devuelve a READY para seguir donde quedó.
    """
    creado = {}

    def armar(corrida: base.Corrida) -> AdaptadorX:
        if armar_cliente is not None:
            cliente = armar_cliente(corrida)
        else:
            from .cliente_navegador import ClienteX
            cliente = ClienteX(log, corrida)
        creado["cliente"] = cliente
        return AdaptadorX(cliente, corrida)

    try:
        base.correr(session, id_sm, log, plazo, armar)
    finally:
        # Pase lo que pase: un Chromium que queda vivo se come la memoria del
        # contenedor hasta que alguien lo note.
        cliente = creado.get("cliente")
        if hasattr(cliente, "cerrar"):
            cliente.cerrar()
