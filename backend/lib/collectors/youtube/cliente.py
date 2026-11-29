"""
Cliente de la Data API de YouTube: cuota, rotación de keys y reintentos.

Todo lo que sabe de HTTP vive acá; `adaptador.py` no importa `googleapiclient`.
La lógica está portada del recolector de `experimentation` y está ganada a los
golpes contra la API real: el timeout de socket, la rotación entre proyectos y
la distinción entre "se terminó" y "se cortó" no son detalles de estilo.
"""

import json
import os
import time
from datetime import datetime, timezone
from typing import NamedTuple

import httplib2
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

# Techo por key. El límite real de Google son 10.000 unidades diarias y es **por
# proyecto de Google Cloud, no por key**: dos keys del mismo proyecto comparten
# cupo y no suman nada.
CUOTA_POR_KEY = 9_500

# Sin esto, una request que se cuelga deja el proceso esperando para siempre. Ya
# pasó: la conexión quedaba en CloseWait y nada la sacaba de ahí.
TIMEOUT_SEGUNDOS = 30

REINTENTOS_DE_RED = 3


class CuotaSinKeys(Exception):
    """No queda ninguna key con presupuesto. Lo traduce `adaptador.py`."""


# Cómo terminó la lectura de un video. Las tres primeras son finales en los que
# lo que se devuelve es todo lo que YouTube tiene; la última no.
COMPLETO = "completo"
INEXISTENTE = "inexistente"
DESACTIVADOS = "desactivados"
INCOMPLETO = "incompleto"


class Lectura(NamedTuple):
    """Los mensajes en rango de un video y cómo terminó de leerlo."""
    mensajes: list[tuple[str, datetime]]
    final: str

    @property
    def completo(self) -> bool:
        """Si `mensajes` es todo lo que YouTube tiene en rango para el video."""
        return self.final != INCOMPLETO


def leer_keys() -> list[str]:
    """`YT_API_KEY_1`, `_2`, `_3`... Una por proyecto de Google Cloud."""
    keys, i = [], 1
    while (k := os.getenv(f"YT_API_KEY_{i}")):
        keys.append(k)
        i += 1
    if not keys:
        raise RuntimeError("No hay ninguna YT_API_KEY_N configurada")
    return keys


def _utc(iso: str) -> datetime:
    """A UTC y sin huso. Es la convención de `date_m` para las seis redes."""
    return (datetime.fromisoformat(iso.replace("Z", "+00:00"))
            .astimezone(timezone.utc).replace(tzinfo=None))


def _estado(error: HttpError) -> int | None:
    return getattr(getattr(error, "resp", None), "status", None)


def _motivo(error: HttpError) -> str | None:
    """El `reason` que da la API (`commentsDisabled`, `videoNotFound`...).

    Sale del cuerpo JSON de la respuesta, no del texto del error: el mismo 403
    lo dan la cuota, los comentarios desactivados y una key inválida, y sólo el
    motivo los distingue.
    """
    try:
        cuerpo = json.loads(error.content)
        return cuerpo["error"]["errors"][0]["reason"]
    except (AttributeError, KeyError, IndexError, TypeError, ValueError):
        return None


def _es_cuota(error: HttpError) -> bool:
    """Distingue el 403 de cuota de los otros 403, como el de comentarios
    desactivados en un video puntual."""
    if _estado(error) != 403:
        return False
    return _motivo(error) in ("quotaExceeded", "dailyLimitExceeded")


class ClienteYouTube:
    """Varias keys, cada una con su presupuesto. Rota sola al agotarse una."""

    def __init__(self, keys: list[str], log, limite: int = CUOTA_POR_KEY):
        self._keys = keys
        self._limite = limite
        self._i = 0
        self._usado = 0
        self._log = log
        self._cli = self._construir()

    def _construir(self):
        return build("youtube", "v3", developerKey=self._keys[self._i],
                     http=httplib2.Http(timeout=TIMEOUT_SEGUNDOS))

    @property
    def keys(self) -> int:
        return len(self._keys)

    @property
    def usada(self) -> int:
        return self._i * self._limite + self._usado

    @property
    def limite(self) -> int:
        return len(self._keys) * self._limite

    def _rotar(self) -> bool:
        if self._i + 1 >= len(self._keys):
            return False
        self._i += 1
        self._usado = 0
        self._cli = self._construir()
        self._log.info("rotacion_key", key=self._i + 1, de=self.keys)
        return True

    def _ejecutar(self, pedido, unidades: int = 1):
        """Cobra, ejecuta, y reintenta de dos formas distintas.

        Por cuota: si Google devuelve `quotaExceeded` de verdad, rota y
        reintenta. Nuestro contador arranca en cero cada corrida pero el de
        Google es acumulado por día, así que una key puede estar agotada aunque
        para nosotros le sobre.

        Por red: los errores transitorios —timeout de socket, SSL, conexión
        reseteada, todo lo que hereda de `OSError`— reintentan el mismo pedido
        con pausa creciente, en vez de tirar abajo una corrida de horas.
        """
        intentos = 0
        while True:
            if self._usado + unidades > self._limite and not self._rotar():
                raise CuotaSinKeys(f"{self.usada} de {self.limite} unidades")
            self._usado += unidades
            try:
                return pedido()
            except HttpError as e:
                if not _es_cuota(e):
                    raise
                if self._rotar():
                    continue
                raise CuotaSinKeys(f"Google la dio por agotada en {self.usada} "
                                   f"de {self.limite} unidades") from e
            except OSError as e:
                intentos += 1
                if intentos > REINTENTOS_DE_RED:
                    raise
                espera = 5 * intentos
                self._log.warning("reintento_red", error=str(e), intento=intentos,
                                  espera=espera)
                time.sleep(espera)

    # ── Llamadas ─────────────────────────────────────────────────────────────

    def canal(self, handle: str) -> tuple[str, str] | None:
        """`(título, playlist de uploads)`. Acepta channel_id o handle. 1 unidad."""
        clave = {"id": handle} if handle.startswith("UC") else {"forHandle": handle.lstrip("@")}
        try:
            resp = self._ejecutar(lambda: self._cli.channels().list(
                part="contentDetails,snippet", **clave).execute())
        except HttpError as e:
            self._log.warning("canal_error", canal=handle, error=str(e))
            return None

        items = resp.get("items", [])
        if not items:
            return None
        return (items[0]["snippet"]["title"],
                items[0]["contentDetails"]["relatedPlaylists"]["uploads"])

    def paginas_del_catalogo(self, playlist: str):
        """Itera el catálogo **entero** en páginas de 50. 1 unidad por página.

        No corta en ninguna fecha: la publicación de un video no dice nada sobre
        si tiene comentarios en rango. Uno de 2019 puede recibir uno mañana.
        """
        token = None
        while True:
            kwargs = dict(part="snippet", playlistId=playlist, maxResults=50)
            if token:
                kwargs["pageToken"] = token
            resp = self._ejecutar(lambda: self._cli.playlistItems().list(**kwargs).execute())

            pagina = []
            for item in resp.get("items", []):
                snip = item["snippet"]
                crudo = snip.get("publishedAt")
                if not crudo:
                    continue
                vid = snip["resourceId"]["videoId"]
                pagina.append((vid, snip.get("title", vid), _utc(crudo)))
            yield pagina

            token = resp.get("nextPageToken")
            if not token:
                return

    def conteos(self, video_ids: list[str]) -> dict[str, int]:
        """`{video_id: commentCount}`. 1 unidad por lote de 50.

        Es la señal de "algo cambió", no una medida de completitud: comparado
        contra lo enumerable se pasa o se queda corto según el video, así que
        sólo sirve contra su propio valor anterior.
        """
        out = {}
        for i in range(0, len(video_ids), 50):
            lote = video_ids[i:i + 50]
            try:
                resp = self._ejecutar(lambda: self._cli.videos().list(
                    part="statistics", id=",".join(lote)).execute())
                for item in resp.get("items", []):
                    out[item["id"]] = int(item.get("statistics", {}).get("commentCount", 0))
            except HttpError as e:
                self._log.warning("conteos_error", error=str(e))
        return out

    def _replies(self, id_hilo: str) -> tuple[list[dict], bool]:
        """`(respuestas, completas)` de un hilo. 1 unidad por página de 100.

        Un error a mitad devuelve lo que trajo con `completas=False`: que una
        respuesta no haya venido no quiere decir que no exista.
        """
        out, vistas, token = [], set(), None
        while True:
            try:
                resp = self._ejecutar(lambda: self._cli.comments().list(
                    part="snippet", parentId=id_hilo, maxResults=100,
                    textFormat="plainText", pageToken=token).execute())
            except HttpError as e:
                self._log.warning("respuestas_error", hilo=id_hilo, error=str(e))
                return out, False
            for r in resp.get("items", []):
                if r["id"] not in vistas:
                    vistas.add(r["id"])
                    out.append(r)
            token = resp.get("nextPageToken")
            if not token:
                return out, True

    def comentarios(self, video_id: str, rango: tuple[datetime, datetime],
                    cortar=None) -> Lectura:
        """Los mensajes de un video que caen en `rango`, y cómo terminó.

        **Recorre la lista de hilos entera**, sin cortar por posición. Se
        verificó contra la API: `order=time` ordena por la fecha del comentario
        de tope, así que una respuesta de hoy puede colgar del hilo más viejo
        del video. En una prueba real había respuestas en rango en la posición
        2.034 de 2.217, y el comentario fijado va a la posición 0 sin importar
        su fecha. Ningún margen de páginas es seguro.

        El rango filtra en el momento para no acumular en memoria lo que se
        va a descartar; el filtro que vale es el de `Corrida.guardar()`.

        Sólo dos errores son un final: YouTube dice que el video no existe o
        que tiene los comentarios desactivados. Cualquier otro —una key
        inválida, un 403 sin motivo conocido, una falla al traer las respuestas
        de un hilo— termina en `INCOMPLETO`, con lo que se haya traído.

        `cortar()` es un predicado opcional: si devuelve True entre páginas, se
        devuelve lo que se lleva como `INCOMPLETO` en vez de perderlo.
        """
        inicio, fin = rango
        mensajes, token = [], None
        vistos: set[str] = set()
        faltan_respuestas = False

        while True:
            try:
                resp = self._ejecutar(lambda: self._cli.commentThreads().list(
                    part="snippet,replies", videoId=video_id, maxResults=100,
                    textFormat="plainText", order="time", pageToken=token).execute())
            except HttpError as e:
                motivo = _motivo(e)
                # Los dos finales descartan lo que se llevaba: si el video ya no
                # existe o se le apagaron los comentarios a mitad de la lectura,
                # lo que YouTube muestra ahora es nada.
                if motivo == "commentsDisabled":
                    return Lectura([], DESACTIVADOS)
                if _estado(e) == 404 and motivo == "videoNotFound":
                    return Lectura([], INEXISTENTE)
                self._log.warning("comentarios_error", video=video_id, error=str(e))
                return Lectura(mensajes, INCOMPLETO)

            for item in resp.get("items", []):
                # La paginación no es un corte estable: si la lista se mueve
                # entre páginas, un hilo vuelve a salir. Sin esto se reinsertan
                # el comentario y todas sus respuestas —en el fijado de un video
                # son cientos— y encima se pagan dos veces.
                if item["id"] in vistos:
                    continue
                vistos.add(item["id"])

                snip = item["snippet"]["topLevelComment"]["snippet"]
                fecha = _utc(snip["publishedAt"])
                if inicio <= fecha < fin:
                    mensajes.append((snip.get("textDisplay", "").strip(), fecha))

                declaradas = item["snippet"].get("totalReplyCount", 0)
                embebidas = item.get("replies", {}).get("comments", [])
                # Las embebidas son a lo sumo 5 y no hay garantía de que sean las
                # más nuevas, así que no alcanzan para descartar el resto.
                if declaradas > len(embebidas):
                    respuestas, completas = self._replies(item["id"])
                    faltan_respuestas = faltan_respuestas or not completas
                else:
                    respuestas = embebidas
                for r in respuestas:
                    rs = r["snippet"]
                    f = _utc(rs["publishedAt"])
                    if inicio <= f < fin:
                        mensajes.append((rs.get("textDisplay", "").strip(), f))

            token = resp.get("nextPageToken")
            if not token:
                return Lectura(mensajes, INCOMPLETO if faltan_respuestas else COMPLETO)
            if cortar is not None and cortar():
                return Lectura(mensajes, INCOMPLETO)
