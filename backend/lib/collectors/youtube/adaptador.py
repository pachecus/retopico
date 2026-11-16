"""
Recolector de YouTube. El foro es el canal, el hilo el video, y los mensajes
los comentarios con sus respuestas.

Los canales se leen de `forum`: `external_id_f` es el handle con el que se
consulta la API, `name_f` el título que la API devuelve. Agregar un canal es
insertar una fila, no tocar código.

Cada corrida hace dos cosas, en este orden: primero relee los videos cuya
última lectura completa tiene más de `DIAS_REFRESCO` días, y con la cuota que
sobre recorre los catálogos como las demás redes. Las dos lecturas dejan cada
video igual a lo que YouTube devuelve en todos los años ya recolectados.
"""

from datetime import datetime, timedelta

from ...db_manager import crud
from .. import base
from .cliente import (
    DESACTIVADOS, INEXISTENTE, ClienteYouTube, CuotaSinKeys, leer_keys,
)

# El `name_sm` que atiende. El despacho sale de acá y no del `service_s` del
# schedule: así el nombre del job es libre y no puede discrepar de la red.
RED = "youtube"

# A los cuántos días de su última lectura completa se vuelve a leer un video
# aunque nada haya cambiado.
DIAS_REFRESCO = 25

# Desde cuándo un video sin releer se cuenta como vencido en el resumen.
DIAS_VENCIDO = 30


class AdaptadorYouTube:
    """Traduce la Data API de YouTube a la interfaz del esqueleto."""

    def __init__(self, cliente: ClienteYouTube, corrida: base.Corrida):
        self._cli = cliente
        self._corrida = corrida
        self._playlists: dict[str, str] = {}
        # Los fija `recorrer_con_refresco`. Sin rango se lee y se guarda sobre
        # la ventana, como antes.
        self._id_sm: int | None = None
        self.rango: tuple[datetime, datetime] | None = None
        self._ultimo_final: str | None = None

    def metricas(self) -> dict:
        """La cuota, y cuántos videos quedan por releer y vencidos.

        Los conteos no pueden tumbar el resumen: si la sesión quedó rota por el
        error que cerró la corrida, se omiten.
        """
        out = {"cuota": self._cli.usada, "limite": self._cli.limite}
        if self._id_sm is not None:
            ahora = datetime.now()
            try:
                out["hilos_por_refrescar"] = crud.contar_hilos_a_refrescar(
                    self._corrida.session, self._id_sm,
                    ahora - timedelta(days=DIAS_REFRESCO))
                out["hilos_vencidos"] = crud.contar_hilos_a_refrescar(
                    self._corrida.session, self._id_sm,
                    ahora - timedelta(days=DIAS_VENCIDO))
            except Exception:
                pass
        return out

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

        El rango es el de los años recolectados si está fijado, y si no la
        ventana.

        Si se acaba la cuota o la franja, devuelve lo que lleva marcado como
        incompleto y le pide el corte a la corrida: el bucle guarda esto y recién
        después levanta. Un video grande son miles de páginas y perderlas sería
        tirar horas de trabajo.
        """
        self._ultimo_final = None
        try:
            lectura = self._cli.comentarios(
                hilo.external_id, self.rango or ventana,
                cortar=self._corrida.vencido)
        except CuotaSinKeys as e:
            self._corrida.pedir_corte(base.CuotaAgotada(str(e)))
            return [], False
        self._ultimo_final = lectura.final
        return lectura.mensajes, lectura.completo

    def guardado(self, hilo: base.Hilo) -> dict:
        """Con rango, que `guardar()` reconcilie. Si YouTube dijo que el video
        no existe o que tiene los comentarios desactivados, sin freno: vacío
        es la respuesta, no una falla."""
        if self.rango is None:
            return {}
        return {"rango": self.rango,
                "forzar": self._ultimo_final in (INEXISTENTE, DESACTIVADOS)}


def _refrescar(corrida: base.Corrida, id_sm: int,
               adaptador: AdaptadorYouTube) -> None:
    """Relee los videos vencidos, del más viejo al más nuevo.

    Va directo por id de video, sin recorrer catálogos: así entran también los
    de canales que ya no se recolectan. La revisión guardada se conserva, para
    que la caminata de después no vuelva a abrir el mismo video si su conteo no
    cambió.
    """
    antes_de = datetime.now() - timedelta(days=DIAS_REFRESCO)
    pendientes = crud.hilos_a_refrescar(corrida.session, id_sm, antes_de)
    inicio, fin = adaptador.rango
    corrida.log.info("refresco", hilos=len(pendientes),
                     desde=inicio.isoformat(), hasta=fin.isoformat())

    for id_t, video, nombre, revision in pendientes:
        corrida.controlar_plazo()
        hilo = base.Hilo(external_id=video, nombre=nombre, revision=revision)
        mensajes, completo = adaptador.mensajes(hilo, corrida.ventana)
        corrida.guardar(id_t, mensajes, completo, revision, refresco=True,
                        hilo=nombre[:60], **adaptador.guardado(hilo))
        if completo:
            corrida.stats["hilos_refrescados"] = (
                corrida.stats.get("hilos_refrescados", 0) + 1)
        if corrida.corte is not None:
            raise corrida.corte


def recorrer_con_refresco(corrida: base.Corrida, id_sm: int,
                          adaptador: AdaptadorYouTube) -> None:
    """El recorrido de YouTube: el refresco primero, la caminata después.

    El orden es la prioridad de la cuota: mientras quede algo vencido, la
    corrida se va en releerlo, y recién lo que sobre recolecta.
    """
    adaptador._id_sm = id_sm
    adaptador.rango = crud.rango_recolectado(corrida.session, id_sm)
    _refrescar(corrida, id_sm, adaptador)
    base.recorrer(corrida, id_sm, adaptador)


def ejecutar(session, id_sm: int, log, plazo: datetime | None = None) -> None:
    """Punto de entrada que llama el orquestador.

    Que la cuota se acabe es lo esperable casi todos los días, así que sale por
    `RecolectorInterrumpido` y el job cierra en INTERRUPTED, que el reset de las
    00:30 devuelve a READY sin que nadie lo toque.
    """
    def armar(corrida: base.Corrida) -> AdaptadorYouTube:
        cliente = ClienteYouTube(leer_keys(), log)
        log.info("keys", cantidad=cliente.keys, presupuesto=cliente.limite)
        return AdaptadorYouTube(cliente, corrida)

    base.correr(session, id_sm, log, plazo, armar,
                caminar=recorrer_con_refresco)
