"""
Scraper de YouTube v2 — reemplaza a insertScrap.py como entrypoint de
producción (ese archivo queda tal cual, sin más cambios).

Corre dos fases, siempre en este orden:

  FASE A (incremental): agarra videos nuevos desde la última corrida de
  cada canal. Es la misma lógica que insertScrap.py.

  FASE B (backfill histórico): camina hacia atrás en el tiempo por la
  playlist de uploads de cada canal, entrelazando canales por fecha real
  de publicación (no por orden de lista ni canal-por-canal completo), para
  que un canal muy activo no monopolice el backfill mientras otro se queda
  esperando. El cursor de cada canal (en qué página de su playlist vamos)
  se persiste en backfill_state.json, no en la base de datos: es estado
  puramente operativo del scraper, no un dato de dominio.

Pensado para correr una vez por día: antes de hacer nada consulta la tabla
`schedule` (service_s='youtube_scraper') y solo corre si está habilitado y
ya pasó el intervalo configurado desde la última corrida. Un disparador
externo (ej. el Programador de tareas de Windows) puede invocar este
script con más frecuencia de la real (ej. cada hora) sin problema: si no
corresponde correr todavía, el script no hace nada y termina.
"""

import argparse
import heapq
import json
import os
import sys
import time
from datetime import date, datetime, timezone, time as dtime
from pathlib import Path

# En Windows la consola suele usar cp1252 por default, que no puede
# imprimir flechas/emojis de los logs de abajo. Mismo fix que bert-experiment.py.
sys.stdout.reconfigure(encoding='utf-8', errors='replace')

import httplib2
from sqlalchemy import create_engine, text
from dotenv import load_dotenv
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

from backfill_state import load_state, save_state

load_dotenv()

# ============================================================
# CONFIGURACIÓN
# ============================================================
DB_USER     = os.getenv('DB_USER')
DB_PASSWORD = os.getenv('DB_PASSWORD')
DB_HOST     = os.getenv('DB_HOST')
DB_PORT     = os.getenv('DB_PORT')
DB_NAME     = "social_media_db"

DATABASE_URL = f"mysql+pymysql://{DB_USER}:{DB_PASSWORD}@{DB_HOST}:{DB_PORT}/{DB_NAME}"
ID_SM        = 4  # 'Youtube' en tabla social_media
QUOTA_LIMIT  = 9_500  # techo de seguridad (límite real de la API: 10,000 unidades/día)

# Sin esto, una request que se cuelga (ej. el servidor cierra la conexión
# a medias) deja el proceso esperando para siempre — nos pasó en la
# práctica: la conexión quedaba en CloseWait y nada la sacaba de ahí.
HTTP_TIMEOUT_SECONDS = 30

CHANNELS = [
    "fedevigevani",
    "elbananerooficial",
    "Aqumadre",
    "uruguaynaturaltv",
    "GekkoH",
    "KAMIKAZES",
    "tibsonm",
    "alaskkag",
    "TrippieSB",
    "CheloBuzz",
]
START_DATE    = date(2026, 1, 1)  # piso de la Fase A en la primerísima corrida de un canal
FETCH_REPLIES = True
DELAY_SECONDS = 0.2

SERVICE_NAME             = "youtube_scraper"
DEFAULT_INTERVAL_SECONDS = 24 * 60 * 60  # 1 día

# Ventana horaria en la que se permite la corrida real del día (hora local
# de esta máquina). El chequeo horario de `schedule` sigue disparando todo
# el día, pero solo hace algo si además cae dentro de esta ventana.
RUN_WINDOW_START = dtime(19, 0)
RUN_WINDOW_END   = dtime(20, 0)

# Un renglón JSON por corrida (JSON Lines): se puede leer/graficar con el
# tiempo sin tener que reescribir el archivo entero en cada corrida, y no
# crece de forma preocupante corriendo una vez por día durante mucho tiempo.
RUN_REPORT_PATH = Path(__file__).parent / "run_reports.jsonl"

# ============================================================
# SQL
# ============================================================
SQL_GET_FORUM = text("""
    SELECT id_f, last_update_f FROM forum
    WHERE id_sm = :id_sm AND name_f = :name_f
    LIMIT 1
""")

SQL_INSERT_FORUM = text("""
    INSERT INTO forum (id_sm, name_f, last_update_f)
    VALUES (:id_sm, :name_f, NULL)
""")

SQL_UPDATE_FORUM = text("""
    UPDATE forum SET last_update_f = :last_update_f
    WHERE id_f = :id_f
""")

SQL_GET_THREAD = text("""
    SELECT id_t, last_update_t FROM thread
    WHERE id_f = :id_f AND name_t = :name_t
    LIMIT 1
""")

SQL_INSERT_THREAD = text("""
    INSERT INTO thread (id_f, name_t, last_update_t)
    VALUES (:id_f, :name_t, NULL)
""")

SQL_UPDATE_THREAD = text("""
    UPDATE thread SET last_update_t = :last_update_t
    WHERE id_t = :id_t
""")

SQL_GET_EXISTING_MESSAGES = text("""
    SELECT message_m, date_m FROM messages WHERE id_t = :id_t
""")

SQL_INSERT_MESSAGE = text("""
    INSERT INTO messages (id_t, message_m, date_m)
    VALUES (:id_t, :message_m, :date_m)
""")

SQL_COUNT_MESSAGES_FOR_THREAD = text("""
    SELECT COUNT(*) FROM messages WHERE id_t = :id_t
""")

SQL_DB_SIZE_MB = text("""
    SELECT ROUND(SUM(data_length + index_length) / 1024 / 1024, 1)
    FROM information_schema.tables
    WHERE table_schema = :db_name
""")

SQL_GET_SCHEDULE = text("""
    SELECT id_schedule, enabled_s, interval_time_s, last_run_s
    FROM schedule WHERE service_s = :service_s
    LIMIT 1
""")

SQL_INSERT_SCHEDULE = text("""
    INSERT INTO schedule (service_s, enabled_s, interval_time_s, last_run_s, status_s)
    VALUES (:service_s, TRUE, :interval_time_s, NULL, 'never_run')
""")

SQL_UPDATE_SCHEDULE = text("""
    UPDATE schedule SET last_run_s = :last_run_s, status_s = :status_s
    WHERE id_schedule = :id_schedule
""")


# ============================================================
# QUOTA TRACKER (multi-key)
# ============================================================

class QuotaExhausted(Exception):
    pass


class MultiKeyYouTubeClient:
    """
    Envuelve una o más API keys de YouTube, cada una con su propio
    presupuesto diario (`limit_per_key`). Mientras la key activa tenga
    presupuesto, se usa tal cual; al agotarse, rota sola a la siguiente key
    (que debe ser de un proyecto de Google Cloud DISTINTO — la cuota de
    10.000/día es por proyecto, no por key, así que dos keys del mismo
    proyecto comparten cupo y no suman nada) sin cortar la corrida.
    Recién levanta QuotaExhausted cuando ya no queda ninguna key con cupo.

    Expone `.client` (el objeto de googleapiclient activo en este momento)
    y `.charge()`/`.used`/`.limit`, compatible con como se usaba el
    QuotaTracker de una sola key.
    """

    def __init__(self, api_keys: list[str], limit_per_key: int = QUOTA_LIMIT):
        if not api_keys:
            raise RuntimeError("No hay ninguna YT_API_KEY configurada en .env")
        self._api_keys      = api_keys
        self._limit_per_key = limit_per_key
        self._key_index     = 0
        self._used_this_key = 0
        self._client        = build("youtube", "v3", developerKey=self._api_keys[0],
                                     http=httplib2.Http(timeout=HTTP_TIMEOUT_SECONDS))

    @property
    def client(self):
        return self._client

    @property
    def key_count(self) -> int:
        return len(self._api_keys)

    @property
    def used(self) -> int:
        """Total consumido, sumando todas las keys ya agotadas más la actual."""
        return self._key_index * self._limit_per_key + self._used_this_key

    @property
    def limit(self) -> int:
        """Presupuesto total entre todas las keys configuradas."""
        return len(self._api_keys) * self._limit_per_key

    def remaining(self) -> int:
        return max(0, self.limit - self.used)

    def charge(self, units: int) -> None:
        """Descuenta unidades de la key activa. Si no alcanza, intenta rotar
        a la siguiente key antes de rendirse con QuotaExhausted."""
        if self._used_this_key + units > self._limit_per_key:
            if not self._rotate_key():
                raise QuotaExhausted(
                    f"Quota insuficiente: {self.used} usadas de {self.limit} disponibles "
                    f"({self.key_count} key(s) configuradas)"
                )
        self._used_this_key += units

    def _rotate_key(self) -> bool:
        """Pasa a la siguiente key configurada. Devuelve False si no queda ninguna más."""
        if self._key_index + 1 >= len(self._api_keys):
            return False
        old_index = self._key_index
        self._key_index += 1
        self._used_this_key = 0
        self._client = build("youtube", "v3", developerKey=self._api_keys[self._key_index],
                              http=httplib2.Http(timeout=HTTP_TIMEOUT_SECONDS))
        print(f"  [YouTube] Key #{old_index + 1} agotó su cuota — "
              f"rotando a la key #{self._key_index + 1} de {self.key_count}.")
        return True


# ============================================================
# HELPERS DE API
# ============================================================

def _load_api_keys() -> list[str]:
    """
    Lee YT_API_KEY (obligatoria) y, si existen, YT_API_KEY_2, YT_API_KEY_3...
    — una por cada proyecto de Google Cloud adicional que se quiera sumar a
    la cuota diaria total.
    """
    primary = os.getenv("YT_API_KEY")
    if not primary:
        raise RuntimeError("YT_API_KEY no encontrada en .env")

    keys = [primary]
    i = 2
    while True:
        extra = os.getenv(f"YT_API_KEY_{i}")
        if not extra:
            break
        keys.append(extra)
        i += 1
    return keys


def _is_quota_exceeded(error: HttpError) -> bool:
    """
    True si el error es un 403 de cuota real de Google (`quotaExceeded` /
    `dailyLimitExceeded`) — a diferencia de otros 403 (ej. comentarios
    desactivados en un video puntual).
    """
    if not hasattr(error, "resp") or error.resp.status != 403:
        return False
    body = str(error)
    return "quotaExceeded" in body or "dailyLimitExceeded" in body


NETWORK_RETRY_LIMIT = 3


def _execute(tracker: MultiKeyYouTubeClient, request_fn, units: int = 1):
    """
    Cobra `units` y ejecuta `request_fn()` (un callable sin argumentos que
    arma y ejecuta el pedido usando tracker.client).

    Dos tipos de reintento, por separado:
    - Si Google devuelve quotaExceeded de verdad, rota a la siguiente key y
      reintenta con el cliente nuevo — nuestro contador interno arranca en 0
      en cada corrida, pero la cuota real de Google es acumulada por día.
    - Si el error es de red transitorio (timeout de socket/SSL, conexión
      reseteada, etc. — todo lo que hereda de OSError, no un HttpError con
      respuesta de Google), reintenta el mismo pedido hasta
      NETWORK_RETRY_LIMIT veces con una pausa creciente, en vez de tirar
      abajo una corrida de horas por un hipo de red puntual.

    Recién si ya no queda ninguna key (para cuota) o se agotan los
    reintentos (para red) se propaga la excepción.
    """
    network_attempts = 0
    while True:
        tracker.charge(units)
        try:
            return request_fn()
        except HttpError as e:
            if _is_quota_exceeded(e) and tracker._rotate_key():
                continue
            raise
        except OSError as e:
            network_attempts += 1
            if network_attempts > NETWORK_RETRY_LIMIT:
                raise
            wait = 5 * network_attempts
            print(f"  [YouTube] Error de red transitorio ({e}) — "
                  f"reintento {network_attempts}/{NETWORK_RETRY_LIMIT} en {wait}s.")
            time.sleep(wait)
            continue


def _get_channel_info(channel: str,
                       tracker: MultiKeyYouTubeClient) -> tuple[str, str] | None:
    """
    Devuelve (channel_title, uploads_playlist_id) o None si no se encuentra.
    Acepta channel_id (empieza con 'UC') o handle (@nombre o nombre).
    Costo: 1 unidad.
    """
    try:
        if channel.startswith("UC"):
            resp = _execute(tracker, lambda: tracker.client.channels().list(
                part="contentDetails,snippet",
                id=channel,
            ).execute())
        else:
            resp = _execute(tracker, lambda: tracker.client.channels().list(
                part="contentDetails,snippet",
                forHandle=channel.lstrip("@"),
            ).execute())
    except HttpError as e:
        print(f"  [YouTube] Error obteniendo canal {channel}: {e}")
        return None

    items = resp.get("items", [])
    if not items:
        print(f"  [YouTube] Canal no encontrado: {channel}")
        return None

    title      = items[0]["snippet"]["title"]
    uploads_id = items[0]["contentDetails"]["relatedPlaylists"]["uploads"]
    return title, uploads_id


def _get_videos_in_range(uploads_playlist_id: str,
                          start_date: date, end_date: date,
                          tracker: MultiKeyYouTubeClient) -> tuple[list[tuple[str, str, date]], bool]:
    """
    FASE A. Devuelve (videos, completo). `videos` son (video_id, video_title,
    published_date) para videos en [start_date, end_date]. La playlist de
    uploads viene de más reciente a más antigua → early-exit al cruzar
    start_date. Costo: 1 unidad por página de 50 videos.

    `completo=False` si se tuvo que cortar por un error (ej. se agotaron
    todas las keys) — quien llama NO debe marcar el canal como sincronizado
    en ese caso, porque `videos` puede ser una lista parcial o vacía sin
    que eso signifique "no hay nada nuevo".
    """
    videos    = []
    next_page = None

    while True:
        kwargs = dict(part="snippet", playlistId=uploads_playlist_id, maxResults=50)
        if next_page:
            kwargs["pageToken"] = next_page

        try:
            resp = _execute(tracker, lambda: tracker.client.playlistItems().list(**kwargs).execute())
        except HttpError as e:
            print(f"  [YouTube] Error paginando playlist {uploads_playlist_id}: {e}")
            return videos, False

        for item in resp.get("items", []):
            snippet       = item["snippet"]
            published_raw = snippet.get("publishedAt", "")
            if not published_raw:
                continue

            published = datetime.fromisoformat(
                published_raw.replace("Z", "+00:00")
            ).astimezone(timezone.utc).date()

            if published < start_date:
                return videos, True  # playlist es newest-first → no hay más en rango

            if published <= end_date:
                video_id    = snippet["resourceId"]["videoId"]
                video_title = snippet.get("title", video_id)
                videos.append((video_id, video_title, published))

        next_page = resp.get("nextPageToken")
        if not next_page:
            return videos, True


def _get_playlist_page(uploads_playlist_id: str, page_token: str | None,
                        tracker: MultiKeyYouTubeClient) -> tuple[list[tuple[datetime, str, str]], str | None]:
    """
    FASE B. Una página cruda (hasta 50 items) de la playlist de uploads, sin
    filtrar por fecha — a diferencia de _get_videos_in_range, acá interesa
    poder seguir pidiendo páginas hasta el video más viejo del canal.
    Devuelve ([(published_dt, video_id, video_title), ...], next_page_token).
    Costo: 1 unidad.

    A propósito NO atrapa HttpError acá: quien llama necesita poder
    distinguir "hubo un error" de "se acabaron las páginas de verdad"
    (ambos casos lucen igual si devolviéramos ([], None) en los dos), así
    que la excepción se deja propagar.
    """
    kwargs = dict(part="snippet", playlistId=uploads_playlist_id, maxResults=50)
    if page_token:
        kwargs["pageToken"] = page_token

    resp = _execute(tracker, lambda: tracker.client.playlistItems().list(**kwargs).execute())

    items = []
    for item in resp.get("items", []):
        snippet       = item["snippet"]
        published_raw = snippet.get("publishedAt", "")
        if not published_raw:
            continue
        published   = datetime.fromisoformat(published_raw.replace("Z", "+00:00")).astimezone(timezone.utc)
        video_id    = snippet["resourceId"]["videoId"]
        video_title = snippet.get("title", video_id)
        items.append((published, video_id, video_title))

    return items, resp.get("nextPageToken")


def _batch_get_yt_counts(video_ids: list[str],
                          tracker: MultiKeyYouTubeClient) -> dict[str, int]:
    """
    Devuelve {video_id: commentCount} consultando la API en lotes de 50.
    Videos eliminados o privados quedan con count=0.
    Costo: 1 unidad por lote de 50 videos.
    """
    result = {}
    for i in range(0, len(video_ids), 50):
        batch = video_ids[i : i + 50]
        try:
            resp = _execute(tracker, lambda: tracker.client.videos().list(
                part="statistics",
                id=",".join(batch),
            ).execute())
            for item in resp.get("items", []):
                count = int(item.get("statistics", {}).get("commentCount", 0))
                result[item["id"]] = count
        except HttpError as e:
            print(f"  [YouTube] Error batch stats: {e}")

    for vid_id in video_ids:
        result.setdefault(vid_id, 0)

    return result


def _get_all_replies(parent_comment_id: str,
                      tracker: MultiKeyYouTubeClient) -> list[dict]:
    """
    Devuelve todos los items de replies de un comment thread.
    Costo: 1 unidad por página de 100 replies.
    """
    replies   = []
    next_page = None

    while True:
        try:
            resp = _execute(tracker, lambda: tracker.client.comments().list(
                part="snippet",
                parentId=parent_comment_id,
                maxResults=100,
                textFormat="plainText",
                pageToken=next_page,
            ).execute())
        except HttpError:
            break

        replies.extend(resp.get("items", []))
        next_page = resp.get("nextPageToken")
        if not next_page:
            break

    return replies


def _get_all_comments_for_video(video_id: str, fetch_replies: bool,
                                 tracker: MultiKeyYouTubeClient,
                                 existing: set[tuple[str, datetime]] | None = None,
                                 allow_early_exit: bool = False
                                 ) -> tuple[list[tuple[str, datetime]], bool]:
    """
    Devuelve (comments, completo). `comments` son (text, datetime) de los
    comentarios del video, pedidos con order='time' (más nuevos primero).

    `completo=False` si se tuvo que cortar por un error real (cuota
    agotada, un 400/500 de YouTube tipo `processingFailure` al paginar muy
    profundo, etc.) — quien llama NO debe marcar el video como terminado en
    ese caso, aunque `comments` tenga datos parciales ya insertables.
    `completo=True` si se llegó al final de verdad (no hay más páginas,
    comentarios desactivados, o el corte temprano por rechequeo).

    Si `allow_early_exit=True` y `existing` tiene datos, corta la
    paginación apenas aparece un comentario de tope (top-level) que ya está
    en `existing` — asumiendo que, viniendo ordenado por fecha, todo lo que
    sigue (más viejo) ya lo tendríamos también. SOLO es seguro usar esto
    cuando `existing` representa un video que ya se procesó COMPLETO antes
    (rechequeo de Fase A): si el video se cortó a mitad de camino en una
    corrida anterior (quota, error de red, etc.), `existing` es apenas una
    porción y cortar temprano dejaría sin traer comentarios más viejos que
    nunca se llegaron a pedir — por eso los llamados desde un video nuevo o
    retomado deben pasar `allow_early_exit=False`.

    Límite conocido: si un comentario viejo (ya guardado) recibe replies
    nuevas después de haber sido marcado como completo, el corte temprano
    no las va a ver — se prioriza no volver a escanear todo el historial
    por sobre ese caso, poco frecuente comparado con comentarios nuevos.

    Maneja 'commentsDisabled' (403) sin lanzar excepción.
    Costo: 1 unidad/página de commentThreads + 1/página de replies cuando hay >5.
    """
    comments  = []
    next_page = None

    while True:
        try:
            resp = _execute(tracker, lambda: tracker.client.commentThreads().list(
                part="snippet,replies",
                videoId=video_id,
                maxResults=100,
                textFormat="plainText",
                order="time",
                pageToken=next_page,
            ).execute())
        except HttpError as e:
            if "commentsDisabled" in str(e) or (hasattr(e, "resp") and e.resp.status == 403
                                                 and not _is_quota_exceeded(e)):
                # Comentarios realmente desactivados: no hay nada más que
                # traer, es un final legítimo.
                print(f"  [YouTube] Comentarios desactivados: {video_id}")
                return comments, True
            if _is_quota_exceeded(e):
                # Llegó hasta acá porque _execute ya intentó rotar de key y
                # no quedaba ninguna con cupo — es un agotamiento real, no
                # un final legítimo.
                print(f"  [YouTube] Se agotó la cuota de todas las keys configuradas: {video_id}")
            else:
                # Ej. HttpError 400 'processingFailure' de YouTube al paginar
                # muy profundo — error real de su servidor, no un final.
                print(f"  [YouTube] Error comentarios {video_id}: {e}")
            return comments, False

        stopped_early = False
        for item in resp.get("items", []):
            top_snip = item["snippet"]["topLevelComment"]["snippet"]
            top_text = top_snip.get("textDisplay", "").strip()
            top_date = datetime.fromisoformat(
                top_snip["publishedAt"].replace("Z", "+00:00")
            ).replace(tzinfo=None)

            if allow_early_exit and existing is not None and (top_text[:500], top_date) in existing:
                stopped_early = True
                break

            comments.append((top_text, top_date))

            total_replies  = item["snippet"].get("totalReplyCount", 0)
            inline_replies = item.get("replies", {}).get("comments", [])

            if fetch_replies and total_replies > len(inline_replies):
                reply_items = _get_all_replies(item["id"], tracker)
            else:
                reply_items = inline_replies

            for r in reply_items:
                rs     = r["snippet"]
                r_text = rs.get("textDisplay", "").strip()
                r_date = datetime.fromisoformat(
                    rs["publishedAt"].replace("Z", "+00:00")
                ).replace(tzinfo=None)
                comments.append((r_text, r_date))

        if stopped_early:
            return comments, True  # corte por rechequeo: sabemos que el resto ya lo teníamos

        next_page = resp.get("nextPageToken")
        if not next_page:
            return comments, True  # se acabaron las páginas de verdad


# ============================================================
# DB: FORO / THREAD / MENSAJES
# ============================================================

def _get_or_create_forum(conn, name_f: str) -> tuple[int, datetime | None]:
    row = conn.execute(SQL_GET_FORUM, {"id_sm": ID_SM, "name_f": name_f}).fetchone()
    if row:
        return row[0], row[1]
    result = conn.execute(SQL_INSERT_FORUM, {"id_sm": ID_SM, "name_f": name_f})
    return result.lastrowid, None


def _mark_forum_done(conn, id_f: int, now: datetime) -> None:
    conn.execute(SQL_UPDATE_FORUM, {"id_f": id_f, "last_update_f": now})


def _get_or_create_thread(conn, id_f: int, name_t: str) -> tuple[int, datetime | None]:
    row = conn.execute(SQL_GET_THREAD, {"id_f": id_f, "name_t": name_t}).fetchone()
    if row:
        return row[0], row[1]
    result = conn.execute(SQL_INSERT_THREAD, {"id_f": id_f, "name_t": name_t})
    return result.lastrowid, None


def _mark_thread_done(conn, id_t: int, now: datetime) -> None:
    conn.execute(SQL_UPDATE_THREAD, {"id_t": id_t, "last_update_t": now})


def _fetch_existing_messages(conn, id_t: int) -> set[tuple[str, datetime]]:
    """
    Trae de una sola vez todos los (mensaje, fecha) ya guardados de un
    thread, para poder chequear duplicados en memoria (set de Python) en
    vez de una consulta a la DB por cada comentario.
    """
    rows = conn.execute(SQL_GET_EXISTING_MESSAGES, {"id_t": id_t}).fetchall()
    return {(row[0], row[1]) for row in rows}


def _insert_new_messages_batch(conn, id_t: int, comments: list[tuple[str, datetime]],
                                existing: set[tuple[str, datetime]]) -> int:
    """
    Filtra los comentarios que ya están en `existing` (ya cargado una sola
    vez con _fetch_existing_messages) e inserta el resto en un solo INSERT
    en lote, en vez de un SELECT+INSERT por comentario.
    """
    to_insert = []
    seen_in_batch = set()  # por si el propio `comments` trae duplicados internos
    for body, comment_date in comments:
        if not body.strip():
            continue
        truncated = body[:500]
        key = (truncated, comment_date)
        if key in existing or key in seen_in_batch:
            continue
        seen_in_batch.add(key)
        to_insert.append({"id_t": id_t, "message_m": truncated, "date_m": comment_date})

    if to_insert:
        conn.execute(SQL_INSERT_MESSAGE, to_insert)

    return len(to_insert)


def _process_video(conn, id_f: int, video_id: str, video_title: str,
                    fetch_replies: bool, tracker: MultiKeyYouTubeClient) -> tuple[str, int]:
    """
    Usado por Fase B: procesa un video puntual (thread + comentarios) si
    todavía no está marcado como terminado. Devuelve (status, mensajes_insertados)
    con status 'skipped', 'processed' o 'partial' (se insertó lo que se
    pudo, pero un error real cortó la descarga — no se marca terminado,
    se reintenta en una corrida futura).
    """
    name_t = f"{video_title[:190]} ({video_id})"
    id_t, last_update_t = _get_or_create_thread(conn, id_f, name_t)
    if last_update_t is not None:
        return "skipped", 0

    # allow_early_exit=False: este video nunca se marcó como terminado, así
    # que `existing` puede ser apenas una porción de una corrida anterior
    # interrumpida — no es seguro asumir que lo que sigue ya lo tenemos.
    existing = _fetch_existing_messages(conn, id_t)
    comments, complete = _get_all_comments_for_video(video_id, fetch_replies, tracker,
                                                       existing=existing, allow_early_exit=False)
    inserted = _insert_new_messages_batch(conn, id_t, comments, existing)

    if not complete:
        print(f"    -> {inserted} mensajes (incompleto, se reintenta después)")
        return "partial", inserted

    _mark_thread_done(conn, id_t, datetime.now())
    print(f"    -> {inserted} mensajes")
    return "processed", inserted


# ============================================================
# FASE A: INCREMENTAL
# ============================================================

def run_phase_a(conn, tracker: MultiKeyYouTubeClient, channels_info: dict,
                 start_date: date, end_date: date,
                 fetch_replies: bool, delay: float, stats: dict) -> None:
    """
    Agarra videos nuevos desde la última corrida de cada canal (mismo
    comportamiento que insertScrap.py, incluyendo el re-chequeo de
    comment count para threads ya marcados como terminados).

    `stats` se muta in-place (no se devuelve) para que, si la quota se
    agota a mitad de esta fase y la excepción se propaga hacia arriba, el
    reporte de la corrida igual refleje el progreso hecho hasta ese punto.
    """
    print("\n=== FASE A: incremental ===")

    for channel, info in channels_info.items():
        if info is None:
            continue
        channel_title, uploads_playlist_id = info
        stats["channels_processed"] += 1

        id_f, forum_last_update = _get_or_create_forum(conn, channel_title)

        if forum_last_update is not None:
            effective_start = forum_last_update.date()
            print(f"\n[Fase A] {channel_title} — incremental desde {effective_start}")
        else:
            effective_start = start_date
            print(f"\n[Fase A] {channel_title} — primera corrida desde {effective_start}")

        videos, complete = _get_videos_in_range(
            uploads_playlist_id, effective_start, end_date, tracker
        )
        stats["videos_found"] += len(videos)
        print(f"  → {len(videos)} videos en el rango (quota usada: {tracker.used})")

        thread_state = {}   # video_id → (id_t, last_update_t)
        already_done = []   # video_ids con last_update_t IS NOT NULL

        for (video_id, video_title, _) in videos:
            name_t = f"{video_title[:190]} ({video_id})"
            id_t, last_update_t = _get_or_create_thread(conn, id_f, name_t)
            thread_state[video_id] = (id_t, last_update_t)
            if last_update_t is not None:
                already_done.append(video_id)

        yt_counts = {}
        if already_done:
            yt_counts = _batch_get_yt_counts(already_done, tracker)
            print(f"  → {len(already_done)} videos chequeados en batch "
                  f"(quota usada: {tracker.used})")

        for (video_id, video_title, _) in videos:
            id_t, last_update_t = thread_state[video_id]
            is_recheck = last_update_t is not None

            if is_recheck:
                yt_count = yt_counts.get(video_id, -1)
                if yt_count >= 0:
                    db_row = conn.execute(
                        SQL_COUNT_MESSAGES_FOR_THREAD, {"id_t": id_t}
                    ).fetchone()
                    db_count = db_row[0] if db_row else 0
                    if db_count >= yt_count:
                        continue

            # allow_early_exit solo cuando el video YA estaba 100% completo
            # antes (rechequeo): ahí sí es seguro asumir que, apenas
            # aparece un comentario ya guardado, todo lo más viejo también
            # lo tenemos. Si el video nunca se terminó (is_recheck=False,
            # p.ej. una corrida anterior se cortó a mitad de camino),
            # `existing` es apenas una porción y cortar temprano dejaría
            # sin traer el resto.
            existing = _fetch_existing_messages(conn, id_t)
            comments, comments_complete = _get_all_comments_for_video(
                video_id, fetch_replies, tracker,
                existing=existing, allow_early_exit=is_recheck
            )
            inserted = _insert_new_messages_batch(conn, id_t, comments, existing)
            stats["messages_inserted"] += inserted

            if comments_complete:
                _mark_thread_done(conn, id_t, datetime.now())
                stats["videos_processed"] += 1
                print(f"  ✅ {video_title[:60]} → {inserted} mensajes "
                      f"(quota: {tracker.used})")
            else:
                stats["videos_partial"] += 1
                print(f"  ⚠️  {video_title[:60]} → {inserted} mensajes, incompleto "
                      f"(se reintenta después, quota: {tracker.used})")
            time.sleep(delay)

        if complete:
            _mark_forum_done(conn, id_f, datetime.now())
        else:
            print(f"  [Fase A] {channel_title}: no se pudo completar el pedido de videos, "
                  f"no se marca como al día — se reintenta en la próxima corrida.")
        conn.commit()


# ============================================================
# FASE B: BACKFILL HISTÓRICO (merge por fecha entre canales)
# ============================================================

def run_phase_b(conn, tracker: MultiKeyYouTubeClient, channels_info: dict,
                 fetch_replies: bool, delay: float, stats: dict) -> None:
    """
    Camina hacia atrás por la playlist de cada canal, entrelazando canales
    por fecha real de publicación (heap por -timestamp) en vez de agotar un
    canal completo antes de pasar al siguiente. Desempate si dos videos de
    canales distintos tienen exactamente la misma fecha: gana el que
    aparece primero en la lista CHANNELS (determinístico, sin más
    significado que ese).

    El cursor de cada canal (backfill_state.json) se confirma en disco
    SOLO cuando una página completa (hasta 50 videos) ya fue procesada de
    punta a punta. Si el proceso se corta a mitad de una página (por
    quota u otro motivo), la próxima corrida vuelve a pedir esa misma
    página (1 unit extra de quota, insignificante) en vez de saltearse
    videos que quedaron sin procesar — los que ya se habían insertado no
    se duplican, quedan marcados en thread.last_update_t.

    `stats` se muta in-place por la misma razón que en run_phase_a: que el
    reporte de la corrida refleje el progreso real aunque la quota se agote
    a mitad de esta fase.
    """
    print("\n=== FASE B: backfill histórico ===")
    state = load_state()

    channels = {}
    for idx, (channel, info) in enumerate(channels_info.items()):
        if info is None:
            continue
        ch_state = state.get(channel, {})
        if ch_state.get("backfill_done"):
            continue

        channel_title, uploads_playlist_id = info
        id_f, _ = _get_or_create_forum(conn, channel_title)
        channels[channel] = {
            "order":               idx,
            "channel_title":       channel_title,
            "uploads_playlist_id": uploads_playlist_id,
            "id_f":                id_f,
            "cursor":              ch_state.get("backfill_page_token"),
            "buffer":              [],
            "_next_cursor":        None,
        }

    if not channels:
        print("  Todos los canales ya tienen su backfill histórico completo.")
        return

    def fetch_next_page(ch_key: str) -> bool:
        """Devuelve False si hubo un error trayendo la página (no se pudo
        completar el pedido) — en ese caso el estado persistido NO se toca,
        para reintentar desde el mismo cursor en la próxima corrida."""
        ch = channels[ch_key]
        try:
            items, next_token = _get_playlist_page(
                ch["uploads_playlist_id"], ch["cursor"], tracker
            )
        except HttpError as e:
            print(f"  [Fase B] {ch['channel_title']}: error trayendo página ({e}). "
                  f"Se reintenta en la próxima corrida.")
            return False
        ch["buffer"]       = items
        ch["_next_cursor"] = next_token
        return True

    def confirm_page_done(ch_key: str) -> bool:
        """Se llama solo cuando el buffer de la página actual quedó vacío.
        Devuelve True si el canal llegó al final de su historial."""
        ch = channels[ch_key]
        ch["cursor"] = ch["_next_cursor"]
        done = ch["cursor"] is None
        state[ch_key] = {"backfill_page_token": ch["cursor"], "backfill_done": done}
        save_state(state)
        return done

    heap   = []
    active = set(channels.keys())

    for ch_key in list(active):
        if not fetch_next_page(ch_key):
            active.discard(ch_key)  # se saltea esta corrida, estado sin tocar
            continue
        if not channels[ch_key]["buffer"]:
            confirm_page_done(ch_key)
            stats["channels_completed"] += 1
            active.discard(ch_key)
        else:
            published = channels[ch_key]["buffer"][0][0]
            heapq.heappush(heap, (-published.timestamp(), channels[ch_key]["order"], ch_key))

    while heap:
        _, _, ch_key = heapq.heappop(heap)
        if ch_key not in active:
            continue
        ch = channels[ch_key]
        published, video_id, video_title = ch["buffer"].pop(0)

        print(f"  [Fase B] {ch['channel_title']} — {video_title[:60]} ({published.date()})")
        status, inserted = _process_video(conn, ch["id_f"], video_id, video_title, fetch_replies, tracker)
        if status == "processed":
            stats["videos_processed"] += 1
            stats["messages_inserted"] += inserted
        elif status == "partial":
            stats["videos_partial"] += 1
            stats["messages_inserted"] += inserted
        else:
            stats["videos_skipped"] += 1
        conn.commit()
        time.sleep(delay)

        if not ch["buffer"]:
            finished = confirm_page_done(ch_key)
            if finished:
                print(f"  [Fase B] {ch['channel_title']}: backfill histórico completo.")
                stats["channels_completed"] += 1
                active.discard(ch_key)
                continue
            if not fetch_next_page(ch_key):
                active.discard(ch_key)  # se saltea esta corrida, estado sin tocar
                continue
            if not ch["buffer"]:
                confirm_page_done(ch_key)
                stats["channels_completed"] += 1
                active.discard(ch_key)
                continue

        next_published = ch["buffer"][0][0]
        heapq.heappush(heap, (-next_published.timestamp(), ch["order"], ch_key))


# ============================================================
# ORQUESTACIÓN DIARIA (tabla `schedule`)
# ============================================================

def _get_schedule_row(conn):
    return conn.execute(SQL_GET_SCHEDULE, {"service_s": SERVICE_NAME}).fetchone()


def _ensure_schedule_row(conn, interval_seconds: int):
    row = _get_schedule_row(conn)
    if row is None:
        conn.execute(SQL_INSERT_SCHEDULE, {
            "service_s":      SERVICE_NAME,
            "interval_time_s": interval_seconds,
        })
        conn.commit()
        row = _get_schedule_row(conn)
    return row


def _is_due(row) -> bool:
    """
    Debido en vez de "¿pasaron 24hs desde last_run_s?" (que se corre de la
    ventana si una corrida se extiende más de lo esperado), se usa "¿ya
    corrió HOY (por fecha de calendario)?". Así, sin importar cuánto dure
    una corrida ni el minuto exacto en que arrancó o terminó dentro de la
    ventana, el día de calendario siguiente siempre vuelve a habilitarla —
    no hay drift acumulable.
    """
    _id_schedule, enabled_s, _interval_time_s, last_run_s = row
    if not enabled_s:
        return False

    now = datetime.now()
    if not (RUN_WINDOW_START <= now.time() < RUN_WINDOW_END):
        return False

    if last_run_s is None:
        return True
    return last_run_s.date() < now.date()


def _update_schedule(conn, id_schedule: int, status: str) -> None:
    conn.execute(SQL_UPDATE_SCHEDULE, {
        "id_schedule": id_schedule,
        "last_run_s":  datetime.now(),
        "status_s":    status,
    })
    conn.commit()


def _write_run_report(tracker: MultiKeyYouTubeClient, phase_a_stats: dict, phase_b_stats: dict,
                       status: str, conn) -> None:
    """
    Agrega una línea a run_reports.jsonl con un puñado de metadatos de esta
    corrida. Se llama tanto si terminó bien / por quota agotada, como si
    reventó con un error inesperado — en ese último caso, phase_a_stats y
    phase_b_stats igual reflejan el progreso hecho hasta el momento del
    error, porque se mutan in-place dentro de cada fase.
    """
    total_row = conn.execute(text("SELECT COUNT(*) FROM messages")).fetchone()
    total = total_row[0] if total_row else None

    db_size_row = conn.execute(SQL_DB_SIZE_MB, {"db_name": DB_NAME}).fetchone()
    db_size_mb = float(db_size_row[0]) if db_size_row and db_size_row[0] is not None else None

    entry = {
        "timestamp":            datetime.now().isoformat(timespec="seconds"),
        "status":                status,
        "quota_used":            tracker.used,
        "quota_limit":           tracker.limit,
        "keys_configured":       tracker.key_count,
        "phase_a":               phase_a_stats,
        "phase_b":               phase_b_stats,
        "total_messages_in_db":  total,
        "db_size_mb":            db_size_mb,
    }
    with open(RUN_REPORT_PATH, "a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")


def _ts() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def run_daily(force: bool = False) -> None:
    """
    Punto de entrada pensado para ser invocado periódicamente (ej. cada
    hora, vía Programador de tareas de Windows). Solo hace trabajo real si
    `schedule.enabled_s` está en TRUE y ya pasó `interval_time_s` desde
    `last_run_s` (o si `force=True`).
    """
    engine = create_engine(DATABASE_URL)
    with engine.connect() as conn:
        row = _ensure_schedule_row(conn, DEFAULT_INTERVAL_SECONDS)
        id_schedule = row[0]

        if not force and not _is_due(row):
            print(f"[{_ts()}] Todavía no corresponde correr. Salteando.")
            return

        print(f"[{_ts()}] === INICIO corrida real ===")
        tracker = MultiKeyYouTubeClient(_load_api_keys(), limit_per_key=QUOTA_LIMIT)
        print(f"[{SERVICE_NAME}] {tracker.key_count} API key(s) configurada(s) "
              f"— presupuesto total: {tracker.limit}.")

        print(f"[{SERVICE_NAME}] Consultando info de {len(CHANNELS)} canales "
              f"(quota: {tracker.used})...")
        channels_info = {ch: _get_channel_info(ch, tracker) for ch in CHANNELS}

        phase_a_stats = {"channels_processed": 0, "videos_found": 0,
                          "videos_processed": 0, "videos_partial": 0, "messages_inserted": 0}
        phase_b_stats = {"videos_processed": 0, "videos_skipped": 0, "videos_partial": 0,
                          "messages_inserted": 0, "channels_completed": 0}

        status = "ok"
        try:
            run_phase_a(conn, tracker, channels_info,
                        START_DATE, date.today(), FETCH_REPLIES, DELAY_SECONDS,
                        phase_a_stats)
            run_phase_b(conn, tracker, channels_info,
                        FETCH_REPLIES, DELAY_SECONDS, phase_b_stats)
        except QuotaExhausted as e:
            print(f"\n[{SERVICE_NAME}] ⚠️  Quota agotada: {e}. Se retoma mañana.")
            conn.commit()
            status = "quota_exhausted"
        except Exception:
            conn.commit()
            # A propósito NO se actualiza `schedule` acá: un error inesperado
            # (ej. timeout de red) suele ser transitorio, y si tocáramos
            # last_run_s la próxima corrida real recién se intentaría mañana
            # en vez de en el próximo chequeo horario. Quota agotada sí
            # actualiza el schedule más abajo, porque ese caso sí amerita
            # esperar al día siguiente.
            _write_run_report(tracker, phase_a_stats, phase_b_stats, "error", conn)
            print(f"[{_ts()}] === FIN corrida real (status: error) ===")
            raise

        total_row = conn.execute(text("SELECT COUNT(*) FROM messages")).fetchone()
        total = total_row[0] if total_row else "?"
        print(f"\n[{SERVICE_NAME}] Listo. Quota usada: {tracker.used}/{tracker.limit}. "
              f"Total mensajes en DB: {total}")

        _update_schedule(conn, id_schedule, status)
        _write_run_report(tracker, phase_a_stats, phase_b_stats, status, conn)
        print(f"[{_ts()}] === FIN corrida real (status: {status}) ===")


# ============================================================
# USO DIRECTO
# ============================================================
if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Scraper de YouTube v2 (incremental + backfill histórico) → social_media_db"
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Ignora el intervalo configurado en `schedule` y corre igual.",
    )
    args = parser.parse_args()

    run_daily(force=args.force)
