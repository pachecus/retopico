import os
import time
import requests
from datetime import date, datetime
from sqlalchemy import create_engine, text
from dotenv import load_dotenv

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
ID_SM        = 3  # 'Reddit' en tabla social_media
HEADERS      = {"User-Agent": "script-tesis/1.0"}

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


# ============================================================
# HELPERS DE SCRAPING
# ============================================================

def _flatten_comments_with_dates(items: list) -> list[tuple[str, datetime]]:
    """Recorre el árbol de comentarios recursivamente y devuelve (body, datetime)."""
    results = []
    for item in items:
        if item["kind"] != "t1":
            continue
        data = item["data"]
        body = data.get("body", "").strip()
        if body and body not in ("[deleted]", "[removed]"):
            results.append((body, datetime.utcfromtimestamp(data["created_utc"])))
        replies = data.get("replies")
        if replies and isinstance(replies, dict):
            results.extend(_flatten_comments_with_dates(replies["data"]["children"]))
    return results


def _fetch_post_comments_with_dates(post_id: str, subreddit: str) -> list[tuple[str, datetime]]:
    url = f"https://www.reddit.com/r/{subreddit}/comments/{post_id}.json"
    try:
        r = requests.get(url, headers=HEADERS, timeout=15)
        r.raise_for_status()
        data = r.json()
        return _flatten_comments_with_dates(data[1]["data"]["children"])
    except Exception as e:
        print(f"  [Reddit] Error comentarios {post_id}: {e}")
        return []


def _fetch_subreddit_posts(subreddit: str, listing: str,
                            start_date: date, end_date: date) -> list[dict]:
    """
    Devuelve todos los posts dentro de [start_date, end_date].
    Con listing='new' aplica early-exit cuando post_date < start_date.
    MAX_SCAN es un techo de seguridad para evitar bucles infinitos.
    """
    MAX_SCAN = 10_000
    posts = []
    after = None
    scanned = 0

    while scanned < MAX_SCAN:
        url = f"https://www.reddit.com/r/{subreddit}/{listing}.json?limit=100"
        if after:
            url += f"&after={after}"

        try:
            r = requests.get(url, headers=HEADERS, timeout=15)
            r.raise_for_status()
            data = r.json()
        except Exception as e:
            print(f"  [Reddit] Error paginando r/{subreddit}: {e}")
            break

        children = data["data"]["children"]
        if not children:
            break

        for child in children:
            p = child["data"]
            post_date = datetime.utcfromtimestamp(p["created_utc"]).date()
            scanned += 1

            if listing == "new" and post_date < start_date:
                return posts

            if start_date <= post_date <= end_date:
                posts.append(p)

        after = data["data"].get("after")
        if not after:
            break

    return posts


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
    Scrapea subreddits en [start_date, end_date] y persiste en DB.

    Comportamiento incremental (igual que GameOver):
    - Primera corrida (last_update_f = NULL): procesa desde start_date.
    - Corridas siguientes: usa last_update_f como start efectivo → solo lo nuevo.
    - Corrida interrumpida: last_update queda NULL → próxima reprocesa sin duplicar.

    config admite:
        subreddits      (list[str])  Default: ["uruguay"]
        listing         (str)        "new" | "hot" | "top". Default: "new"

        delay_seconds   (float)      Pausa entre requests. Default: 1.0
    """
    subreddits = config.get("subreddits", ["uruguay"])
    listing    = config.get("listing", "new")
    delay      = config.get("delay_seconds", 1.0)

    engine = create_engine(DATABASE_URL)

    with engine.connect() as conn:
        for subreddit in subreddits:
            forum_name = f"r/{subreddit}"

            id_f, forum_last_update = _get_or_create_forum(conn, forum_name)

            if forum_last_update is not None:
                effective_start = forum_last_update.date()
                print(f"\n[Reddit] {forum_name} — incremental desde {effective_start}")
            else:
                effective_start = start_date
                print(f"\n[Reddit] {forum_name} — primera corrida desde {effective_start}")

            posts = _fetch_subreddit_posts(subreddit, listing,
                                            effective_start, end_date)
            print(f"  → {len(posts)} posts encontrados")

            for p in posts:
                post_id   = p["id"]
                post_date = datetime.utcfromtimestamp(p["created_utc"])

                id_t, last_update_t = _get_or_create_thread(conn, id_f, post_id)

                if last_update_t is not None:
                    continue  # ya procesado completamente en una corrida anterior

                inserted = 0

                selftext = p.get("selftext", "").strip()
                if selftext and selftext not in ("[deleted]", "[removed]"):
                    if _insert_message_if_not_exists(conn, id_t, selftext, post_date):
                        inserted += 1

                comments = _fetch_post_comments_with_dates(post_id, subreddit)
                for body, comment_date in comments:
                    if _insert_message_if_not_exists(conn, id_t, body, comment_date):
                        inserted += 1

                _mark_thread_done(conn, id_t, datetime.now())
                print(f"  ✅ {p['title'][:60]} → {inserted} mensajes insertados")
                time.sleep(delay)

            _mark_forum_done(conn, id_f, datetime.now())
            conn.commit()

        total_row = conn.execute(text("SELECT COUNT(*) FROM messages")).fetchone()
        total = total_row[0] if total_row else "?"

    print(f"\n[Reddit] Listo. Total mensajes en DB: {total}")


# ============================================================
# USO DIRECTO
# ============================================================
if __name__ == "__main__":
    fetch(
        start_date = date(2026, 4, 1),
        end_date   = date.today(),
        config     = {
            "subreddits": [
                "uruguay",
                "CharruaDevs",
                "monte_video",
                "MotosUy",
                "Burises",
                "AutosUy",
                "Alfajor",
            ],
            "listing":       "new",

            "delay_seconds": 1.0,
        }
    )
