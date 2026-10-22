"""
Scraper de YouTube. El foro es el canal, el hilo el video, y los mensajes
los comentarios con sus respuestas.

Los canales se leen de `forum`: `external_id_f` es el handle con el que se
consulta la API, `name_f` el título que la API devuelve. Agregar un canal es
insertar una fila, no tocar código.
"""

from datetime import datetime

from .. import base
from .cliente import ClienteYouTube, CuotaSinKeys, leer_keys

# El `name_sm` que atiende. El despacho sale de acá y no del `service_s` del
# schedule: así el nombre del job es libre y no puede discrepar de la red.
RED = "youtube"


class AdaptadorYouTube:
    """Traduce la Data API de YouTube a la interfaz del esqueleto."""

    def __init__(self, cliente: ClienteYouTube, corrida: base.Corrida):
        self._cli = cliente
        self._corrida = corrida
        self._playlists: dict[str, str] = {}

    def metricas(self) -> dict:
        return {"cuota": self._cli.usada, "limite": self._cli.limite}

    def resolver(self, foro: base.Foro) -> base.Foro | None:
        try:
            info = self._cli.canal(foro.external_id)
        except CuotaSinKeys as e:
            # Sin esto la cuota escapa como excepción común y el job cierra en
            # ERROR, que es terminal. Quedarse sin cuota es lo esperable, no una
            # falla: tiene que salir por INTERRUPTED.
            self._corrida.pedir_corte(base.CuotaAgotada(str(e)))
            return None
        if info is None:
            return None
        titulo, playlist = info
        self._playlists[foro.external_id] = playlist
        return foro._replace(nombre=titulo)

    def hilos(self, foro: base.Foro):
        """El catálogo, de a 50, con el conteo de comentarios de cada video.

        Se pide la página y enseguida los conteos de esos mismos 50: 2 unidades
        por cada 50 videos. Ese conteo es lo que después permite saltear sin
        abrir los que no cambiaron.

        **Los videos publicados después de la ventana se descartan sin pedir su
        conteo**: un comentario no puede ser anterior a su video, así que un
        video de 2026 no tiene nada que aportar al año 2019. Los anteriores a la
        ventana sí se miran, porque un video viejo puede recibir comentarios
        nuevos en cualquier momento.
        """
        _, fin = self._corrida.ventana
        playlist = self._playlists[foro.external_id]

        try:
            for pagina in self._cli.paginas_del_catalogo(playlist):
                candidatos = [(v, t, f) for v, t, f in pagina if f < fin]
                if not candidatos:
                    continue
                conteos = self._cli.conteos([vid for vid, _, _ in candidatos])
                for vid, titulo, publicado in candidatos:
                    cuenta = conteos.get(vid)
                    yield base.Hilo(
                        external_id=vid,
                        nombre=titulo,
                        fecha=publicado,
                        revision=None if cuenta is None else str(cuenta),
                    )
        except CuotaSinKeys as e:
            # Se corta la caminata y se pide el corte. El esqueleto no marca el
            # foro como cubierto: quedó a medias.
            self._corrida.pedir_corte(base.CuotaAgotada(str(e)))
            return

    def mensajes(self, hilo: base.Hilo, ventana: tuple[datetime, datetime]):
        """Los comentarios en rango del video, recorriéndolo entero.

        Si se acaba la cuota o la franja, devuelve lo que lleva marcado como
        incompleto y le pide el corte a la corrida: el bucle guarda esto y recién
        después levanta. Un video grande son miles de páginas y perderlas sería
        tirar horas de trabajo.
        """
        try:
            lectura = self._cli.comentarios(
                hilo.external_id, ventana, cortar=self._corrida.vencido)
            return lectura.mensajes, lectura.completo
        except CuotaSinKeys as e:
            self._corrida.pedir_corte(base.CuotaAgotada(str(e)))
            return [], False


def ejecutar(session, id_sm: int, log, plazo: datetime | None = None) -> None:
    """Punto de entrada que llama el orquestador.

    Que la cuota se acabe es lo esperable casi todos los días, así que sale por
    `ScraperInterrumpido` y el job cierra en INTERRUPTED, que el reset de las
    00:30 devuelve a READY sin que nadie lo toque.
    """
    def armar(corrida: base.Corrida) -> AdaptadorYouTube:
        cliente = ClienteYouTube(leer_keys(), log)
        log.info("keys", cantidad=cliente.keys, presupuesto=cliente.limite)
        return AdaptadorYouTube(cliente, corrida)

    base.correr(session, id_sm, log, plazo, armar)
