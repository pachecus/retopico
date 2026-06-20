import argparse
import os
import time
from datetime import date, datetime, timezone
from sqlalchemy import create_engine, text
from dotenv import load_dotenv
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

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
START_DATE    = date(2026, 1, 1) # yyyy/mm/dd
FETCH_REPLIES = True
DELAY_SECONDS = 0.2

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

SQL_EXISTS_MESSAGE = text("""
    SELECT 1 FROM messages
    WHERE id_t = :id_t
      AND message_m = :message_m
      AND date_m = :date_m
    LIMIT 1
""")

SQL_INSERT_MESSAGE = text("""
    INSERT INTO messages (id_t, message_m, clean_message_m, date_m)
    VALUES (:id_t, :message_m, NULL, :date_m)
""")

SQL_COUNT_MESSAGES_FOR_THREAD = text("""
    SELECT COUNT(*) FROM messages WHERE id_t = :id_t
""")


# ============================================================
# QUOTA TRACKER
# ============================================================

class QuotaExhausted(Exception):
    pass


class QuotaTracker:
    def __init__(self, limit: int = QUOTA_LIMIT):
        self.used  = 0
        self.limit = limit

    def charge(self, units: int) -> None:
        """Descuenta unidades del presupuesto. Lanza QuotaExhausted si no alcanza."""
        if self.used + units > self.limit:
            raise QuotaExhausted(
                f"Quota insuficiente: {self.used} usadas de {self.limit} disponibles"
            )
        self.used += units

    def remaining(self) -> int:
        return max(0, self.limit - self.used)


# ============================================================
# HELPERS DE API
# ============================================================

def _build_yt_client():
    api_key = os.getenv("YT_API_KEY")
    if not api_key:
        raise RuntimeError("YT_API_KEY no encontrada en .env")
    return build("youtube", "v3", developerKey=api_key)


def _get_channel_info(youtube, channel: str,
                       tracker: QuotaTracker) -> tuple[str, str] | None:
    """
    Devuelve (channel_title, uploads_playlist_id) o None si no se encuentra.
    Acepta channel_id (empieza con 'UC') o handle (@nombre o nombre).
    Costo: 1 unidad.
    """
    tracker.charge(1)
    try:
        if channel.startswith("UC"):
            resp = youtube.channels().list(
                part="contentDetails,snippet",
                id=channel,
            ).execute()
        else:
            resp = youtube.channels().list(
                part="contentDetails,snippet",
                forHandle=channel.lstrip("@"),
            ).execute()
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


def _get_videos_in_range(youtube, uploads_playlist_id: str,
                          start_date: date, end_date: date,
                          tracker: QuotaTracker) -> list[tuple[str, str, date]]:
    """
    Devuelve (video_id, video_title, published_date) para videos en [start_date, end_date].
    La playlist de uploads viene de más reciente a más antigua → early-exit al cruzar start_date.
    Costo: 1 unidad por página de 50 videos.
    """
    videos    = []
    next_page = None

    while True:
        tracker.charge(1)
        kwargs = dict(part="snippet", playlistId=uploads_playlist_id, maxResults=50)
        if next_page:
            kwargs["pageToken"] = next_page

        try:
            resp = youtube.playlistItems().list(**kwargs).execute()
        except HttpError as e:
            print(f"  [YouTube] Error paginando playlist {uploads_playlist_id}: {e}")
            break

        for item in resp.get("items", []):
            snippet       = item["snippet"]
            published_raw = snippet.get("publishedAt", "")
            if not published_raw:
                continue

            published = datetime.fromisoformat(
                published_raw.replace("Z", "+00:00")
            ).astimezone(timezone.utc).date()

            if published < start_date:
                return videos  # playlist es newest-first → no hay más en rango

            if published <= end_date:
                video_id    = snippet["resourceId"]["videoId"]
                video_title = snippet.get("title", video_id)
                videos.append((video_id, video_title, published))

        next_page = resp.get("nextPageToken")
        if not next_page:
            break

    return videos


def _batch_get_yt_counts(youtube, video_ids: list[str],
                          tracker: QuotaTracker) -> dict[str, int]:
    """
    Devuelve {video_id: commentCount} consultando la API en lotes de 50.
    Videos eliminados o privados quedan con count=0.
    Costo: 1 unidad por lote de 50 videos.
    """
    result = {}
    for i in range(0, len(video_ids), 50):
        batch = video_ids[i : i + 50]
        tracker.charge(1)
        try:
            resp = youtube.videos().list(
                part="statistics",
                id=",".join(batch),
            ).execute()
            for item in resp.get("items", []):
                count = int(item.get("statistics", {}).get("commentCount", 0))
                result[item["id"]] = count
        except HttpError as e:
            print(f"  [YouTube] Error batch stats: {e}")

    for vid_id in video_ids:
        result.setdefault(vid_id, 0)

    return result


def _get_all_replies(youtube, parent_comment_id: str,
                     tracker: QuotaTracker) -> list[dict]:
    """
    Devuelve todos los items de replies de un comment thread.
    Costo: 1 unidad por página de 100 replies.
    """
    replies   = []
    next_page = None

    while True:
        tracker.charge(1)
        try:
            resp = youtube.comments().list(
                part="snippet",
                parentId=parent_comment_id,
                maxResults=100,
                textFormat="plainText",
                pageToken=next_page,
            ).execute()
        except HttpError:
            break

        replies.extend(resp.get("items", []))
        next_page = resp.get("nextPageToken")
        if not next_page:
            break

    return replies


def _get_all_comments_for_video(youtube, video_id: str, fetch_replies: bool,
                                 tracker: QuotaTracker) -> list[tuple[str, datetime]]:
    """
    Devuelve (text, datetime) de todos los comentarios del video.
    Si fetch_replies=True y un thread tiene más de 5 replies inline, las descarga completas.
    Maneja 'commentsDisabled' (403) sin lanzar excepción.
    Costo: 1 unidad/página de commentThreads + 1/página de replies cuando hay >5.
    """
    comments  = []
    next_page = None

    while True:
        tracker.charge(1)
        try:
            resp = youtube.commentThreads().list(
                part="snippet,replies",
                videoId=video_id,
                maxResults=100,
                textFormat="plainText",
                pageToken=next_page,
            ).execute()
        except HttpError as e:
            if "commentsDisabled" in str(e) or (hasattr(e, "resp") and e.resp.status == 403):
                print(f"  [YouTube] Comentarios desactivados: {video_id}")
            else:
                print(f"  [YouTube] Error comentarios {video_id}: {e}")
            break

        for item in resp.get("items", []):
            top_snip = item["snippet"]["topLevelComment"]["snippet"]
            top_text = top_snip.get("textDisplay", "").strip()
            top_date = datetime.fromisoformat(
                top_snip["publishedAt"].replace("Z", "+00:00")
            ).replace(tzinfo=None)
            comments.append((top_text, top_date))

            total_replies  = item["snippet"].get("totalReplyCount", 0)
            inline_replies = item.get("replies", {}).get("comments", [])

            if fetch_replies and total_replies > len(inline_replies):
                reply_items = _get_all_replies(youtube, item["id"], tracker)
            else:
                reply_items = inline_replies

            for r in reply_items:
                rs     = r["snippet"]
                r_text = rs.get("textDisplay", "").strip()
                r_date = datetime.fromisoformat(
                    rs["publishedAt"].replace("Z", "+00:00")
                ).replace(tzinfo=None)
                comments.append((r_text, r_date))

        next_page = resp.get("nextPageToken")
        if not next_page:
            break

    return comments


# ============================================================
# DB: OBTENER O CREAR FORO/THREAD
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


def _insert_message_if_not_exists(conn, id_t: int, body: str, date_m: datetime) -> bool:
    truncated = body[:500]
    exists = conn.execute(SQL_EXISTS_MESSAGE, {
        "id_t":      id_t,
        "message_m": truncated,
        "date_m":    date_m,
    }).fetchone()
    if not exists:
        conn.execute(SQL_INSERT_MESSAGE, {
            "id_t":      id_t,
            "message_m": truncated,
            "date_m":    date_m,
        })
        return True
    return False


# ============================================================
# ENTRY POINT
# ============================================================

def fetch(start_date: date, end_date: date, config: dict) -> None:
    """
    Scrapea canales de YouTube en [start_date, end_date] y persiste en DB.

    Comportamiento incremental:
    - Primera corrida (last_update_f = NULL): procesa desde start_date.
    - Corridas siguientes: usa last_update_f como effective_start → solo videos nuevos.
    - Videos ya procesados (last_update_t IS NOT NULL): compara commentCount de YouTube
      con mensajes en DB. Si coinciden → skip. Si YouTube tiene más → re-procesar.
    - Corrida interrumpida por quota: videos incompletos quedan con last_update_t=NULL
      y se retoman en la próxima ejecución sin perder lo ya guardado.

    config admite:
        channels        (list[str])  IDs de canal ('UCxxxxx') o handles ('@nombre').
        fetch_replies   (bool)       Descargar todas las replies. Default: True
        delay_seconds   (float)      Pausa entre videos. Default: 0.2
        quota_limit     (int)        Unidades máximas a consumir. Default: 9500
    """
    channels      = config.get("channels", [])
    fetch_replies = config.get("fetch_replies", True)
    delay         = config.get("delay_seconds", 0.2)
    quota_limit   = config.get("quota_limit", QUOTA_LIMIT)

    tracker = QuotaTracker(limit=quota_limit)
    youtube = _build_yt_client()
    engine  = create_engine(DATABASE_URL)

    with engine.connect() as conn:
        for channel in channels:
            info = _get_channel_info(youtube, channel, tracker)
            if info is None:
                continue
            channel_title, uploads_playlist_id = info

            id_f, forum_last_update = _get_or_create_forum(conn, channel_title)

            if forum_last_update is not None:
                effective_start = forum_last_update.date()
                print(f"\n[YouTube] {channel_title} — incremental desde {effective_start}")
            else:
                effective_start = start_date
                print(f"\n[YouTube] {channel_title} — primera corrida desde {effective_start}")

            try:
                videos = _get_videos_in_range(
                    youtube, uploads_playlist_id, effective_start, end_date, tracker
                )
                print(f"  → {len(videos)} videos en el rango "
                      f"(quota usada: {tracker.used})")

                # Pre-crear threads y detectar cuáles ya fueron procesados,
                # para poder hacer el batch de stats en una sola pasada eficiente.
                thread_state   = {}   # video_id → (id_t, last_update_t)
                already_done   = []   # video_ids con last_update_t IS NOT NULL

                for (video_id, video_title, _) in videos:
                    name_t = f"{video_title[:190]} ({video_id})"
                    id_t, last_update_t = _get_or_create_thread(conn, id_f, name_t)
                    thread_state[video_id] = (id_t, last_update_t)
                    if last_update_t is not None:
                        already_done.append(video_id)

                # Batch: obtener commentCount de YouTube para los ya procesados
                yt_counts = {}
                if already_done:
                    yt_counts = _batch_get_yt_counts(youtube, already_done, tracker)
                    print(f"  → {len(already_done)} videos chequeados en batch "
                          f"(quota usada: {tracker.used})")

                for (video_id, video_title, _) in videos:
                    id_t, last_update_t = thread_state[video_id]

                    # Skip si ya está sincronizado con YouTube
                    if last_update_t is not None:
                        yt_count = yt_counts.get(video_id, -1)
                        if yt_count >= 0:
                            db_row   = conn.execute(
                                SQL_COUNT_MESSAGES_FOR_THREAD, {"id_t": id_t}
                            ).fetchone()
                            db_count = db_row[0] if db_row else 0
                            if db_count >= yt_count:
                                continue

                    comments = _get_all_comments_for_video(
                        youtube, video_id, fetch_replies, tracker
                    )

                    inserted = 0
                    for (body, comment_date) in comments:
                        if not body.strip():
                            continue
                        if _insert_message_if_not_exists(conn, id_t, body, comment_date):
                            inserted += 1

                    _mark_thread_done(conn, id_t, datetime.now())
                    print(f"  ✅ {video_title[:60]} → {inserted} mensajes "
                          f"(quota: {tracker.used})")
                    time.sleep(delay)

                _mark_forum_done(conn, id_f, datetime.now())
                conn.commit()

            except QuotaExhausted as e:
                print(f"\n[YouTube] ⚠️  {e}")
                print(f"  Canal '{channel_title}' incompleto. "
                      f"Reejecutar mañana para continuar.")
                conn.commit()
                break  # no hay quota para más canales

        total_row = conn.execute(text("SELECT COUNT(*) FROM messages")).fetchone()
        total = total_row[0] if total_row else "?"

    print(f"\n[YouTube] Listo. Quota usada: {tracker.used}/{tracker.limit}. "
          f"Total mensajes en DB: {total}")


# ============================================================
# USO DIRECTO
# ============================================================
if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Scraper de YouTube → social_media_db")
    parser.add_argument(
        "--reset",
        action="store_true",
        help="Resetea last_update_f de todos los canales de YouTube antes de correr.",
    )
    parser.add_argument(
        "--start",
        type=date.fromisoformat,
        default=START_DATE,
        metavar="YYYY-MM-DD",
        help=f"Fecha de inicio del scraping (default: {START_DATE}).",
    )
    args = parser.parse_args()

    if args.reset:
        engine = create_engine(DATABASE_URL)
        with engine.connect() as conn:
            conn.execute(text("UPDATE forum SET last_update_f = NULL WHERE id_sm = :id_sm"),
                         {"id_sm": ID_SM})
            conn.commit()
        print(f"[YouTube] Reset: last_update_f = NULL para todos los canales de YouTube.")

    fetch(
        start_date = args.start,
        end_date   = date.today(),
        config     = {
            "channels":      CHANNELS,
            "fetch_replies": FETCH_REPLIES,
            "delay_seconds": DELAY_SECONDS,
            "quota_limit":   QUOTA_LIMIT,
        }
    )
