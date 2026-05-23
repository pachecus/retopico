import os
import re
import time
import requests
from bs4 import BeautifulSoup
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
BASE_URL     = "https://www.gameover.uy/archive/index.php"
ID_SM        = 2  # 'GameOver Uruguay' en tabla social_media
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/120.0.0.0 Safari/537.36"
    )
}

# ============================================================
# SQL
# ============================================================

# Buscar foro por nombre y red social
SQL_GET_FORUM = text("""
    SELECT id_f FROM forum
    WHERE id_sm = :id_sm AND name_f = :name_f
    LIMIT 1
""")

# Insertar foro nuevo
SQL_INSERT_FORUM = text("""
    INSERT INTO forum (id_sm, name_f, last_update_f)
    VALUES (:id_sm, :name_f, :last_update_f)
""")

# Actualizar last_update de foro existente
SQL_UPDATE_FORUM = text("""
    UPDATE forum SET last_update_f = :last_update_f
    WHERE id_f = :id_f
""")

# Buscar thread por nombre y foro
SQL_GET_THREAD = text("""
    SELECT id_t FROM thread
    WHERE id_f = :id_f AND name_t = :name_t
    LIMIT 1
""")

# Insertar thread nuevo
SQL_INSERT_THREAD = text("""
    INSERT INTO thread (id_f, name_t, last_update_t)
    VALUES (:id_f, :name_t, :last_update_t)
""")

# Actualizar last_update de thread existente
SQL_UPDATE_THREAD = text("""
    UPDATE thread SET last_update_t = :last_update_t
    WHERE id_t = :id_t
""")

# Verificar si un mensaje ya existe (por thread, texto limpio y fecha)
SQL_EXISTS_MESSAGE = text("""
    SELECT 1 FROM messages
    WHERE id_t = :id_t
      AND clean_message_m = :clean_message_m
      AND date_m = :date_m
    LIMIT 1
""")

# Insertar mensaje
SQL_INSERT_MESSAGE = text("""
    INSERT INTO messages (id_t, message_m, clean_message_m, date_m)
    VALUES (:id_t, :message_m, :clean_message_m, :date_m)
""")


# ============================================================
# HELPERS DE PARSEO
# ============================================================

def _limpiar_texto(texto: str) -> str:
    return re.sub(r'\s+', ' ', texto).strip()


def _parse_date(posttop_text: str) -> datetime | None:
    """
    Extrae fecha y hora del encabezado de post de GameOver.
    Formato encontrado: 'Usuario21-05-2015, 10:33 AM'
    """
    m = re.search(r'(\d{2}-\d{2}-\d{4},\s*\d{1,2}:\d{2}\s*(?:AM|PM))', posttop_text)
    if m:
        try:
            return datetime.strptime(m.group(1).strip(), "%d-%m-%Y, %I:%M %p")
        except ValueError:
            pass
    # Fallback: solo fecha sin hora
    m2 = re.search(r'(\d{2}-\d{2}-\d{4})', posttop_text)
    if m2:
        try:
            return datetime.strptime(m2.group(1), "%d-%m-%Y")
        except ValueError:
            pass
    return None


def _get_last_page(soup: BeautifulSoup, current_id: str) -> int:
    return 1
    max_page = 1
    for link in soup.find_all("a"):
        href = link.get("href", "")
        m = re.search(rf"{current_id}-p-(\d+)", href)
        if m:
            max_page = max(max_page, int(m.group(1)))
    return max_page


# ============================================================
# DB: UPSERT FORO Y THREAD
# ============================================================

def _upsert_forum(conn, name_f: str, now: datetime) -> int:
    """Devuelve id_f. Inserta si no existe, actualiza last_update si existe."""
    row = conn.execute(SQL_GET_FORUM, {"id_sm": ID_SM, "name_f": name_f}).fetchone()
    if row:
        id_f = row[0]
        conn.execute(SQL_UPDATE_FORUM, {"id_f": id_f, "last_update_f": now})
        return id_f
    result = conn.execute(SQL_INSERT_FORUM, {"id_sm": ID_SM, "name_f": name_f, "last_update_f": now})
    return result.lastrowid


def _upsert_thread(conn, id_f: int, name_t: str, now: datetime) -> int:
    """Devuelve id_t. Inserta si no existe, actualiza last_update si existe."""
    row = conn.execute(SQL_GET_THREAD, {"id_f": id_f, "name_t": name_t}).fetchone()
    if row:
        id_t = row[0]
        conn.execute(SQL_UPDATE_THREAD, {"id_t": id_t, "last_update_t": now})
        return id_t
    result = conn.execute(SQL_INSERT_THREAD, {"id_f": id_f, "name_t": name_t, "last_update_t": now})
    return result.lastrowid


# ============================================================
# SCRAPING
# ============================================================

def _get_forum_ids(config: dict) -> list[str]:
    forums = config.get("forums", [])
    if forums:
        return [f"f-{f}" for f in forums]

    print("  [GameOver] forums: [] — scrapeando índice completo (puede tardar)")
    try:
        r = requests.get(BASE_URL, headers=HEADERS, timeout=10)
        soup = BeautifulSoup(r.text, "html.parser")
        ids, seen = [], set()
        for link in soup.find_all("a"):
            href = link.get("href", "")
            m = re.search(r"(f-\d+)", href)
            if m and m.group(1) not in seen:
                seen.add(m.group(1))
                ids.append(m.group(1))
        return ids
    except Exception as e:
        print(f"  [GameOver] Error obteniendo índice de foros: {e}")
        return []


def _get_forum_name(forum_id: str) -> str:
    """Intenta obtener el nombre del foro desde su página de índice."""
    try:
        r = requests.get(f"{BASE_URL}/{forum_id}-p-1.html", headers=HEADERS, timeout=10)
        if r.status_code != 200:
            return forum_id
        soup = BeautifulSoup(r.text, "html.parser")
        # El título del foro suele estar en <h1> o <title>
        h1 = soup.find("h1")
        if h1 and h1.text.strip():
            return h1.text.strip()[:200]
        title = soup.find("title")
        if title and title.text.strip():
            return title.text.strip()[:200]
    except Exception:
        pass
    return forum_id  # fallback: usar el id como nombre


def _get_thread_ids_and_names(forum_id: str, delay: float, max_pages: int) -> list[tuple[str, str]]:
    """Devuelve lista de (thread_id, thread_name) de las primeras max_pages del foro."""
    threads, seen = [], set()
    for page in range(1, max_pages + 1):
        url = f"{BASE_URL}/{forum_id}-p-{page}.html"
        try:
            r = requests.get(url, headers=HEADERS, timeout=10)
            if r.status_code != 200:
                break
            soup = BeautifulSoup(r.text, "html.parser")
            found = 0
            for link in soup.find_all("a"):
                href = link.get("href", "")
                m = re.search(r"(t-\d+)", href)
                if m and m.group(1) not in seen:
                    seen.add(m.group(1))
                    name = link.text.strip()[:200] or m.group(1)
                    threads.append((m.group(1), name))
                    found += 1
            if found == 0:
                break
            time.sleep(delay)
        except Exception as e:
            print(f"  [GameOver] Error obteniendo hilos de {forum_id} página {page}: {e}")
            break
    return threads


def _scrape_and_insert_thread(conn, thread_id: str, thread_name: str,
                               id_f: int, start_date: date, end_date: date,
                               delay: float) -> int:
    """
    Scrapea todos los mensajes del thread en el rango de fechas
    e inserta los nuevos en la DB. Devuelve la cantidad insertada.
    """
    try:
        r = requests.get(f"{BASE_URL}/{thread_id}-p-1.html", headers=HEADERS, timeout=10)
        if r.status_code != 200:
            return 0
        soup = BeautifulSoup(r.text, "html.parser")
        last_page = _get_last_page(soup, thread_id)
    except Exception as e:
        print(f"  [GameOver] Error leyendo {thread_id} página 1: {e}")
        return 0

    inserted = 0
    now = datetime.now()

    # Upsert del thread en DB
    id_t = _upsert_thread(conn, id_f, thread_name, now)

    # Iterar páginas de atrás hacia adelante para cortar antes si es posible
    for page in range(last_page, 0, -1):
        if page == 1:
            current_soup = soup
        else:
            time.sleep(delay)
            try:
                r = requests.get(f"{BASE_URL}/{thread_id}-p-{page}.html", headers=HEADERS, timeout=10)
                if r.status_code != 200:
                    continue
                current_soup = BeautifulSoup(r.text, "html.parser")
            except Exception as e:
                print(f"  [GameOver] Error en {thread_id} página {page}: {e}")
                continue

        posts = (current_soup.find_all("div", class_="post") or
                 current_soup.find_all("div", class_="posttext"))
        if not posts:
            continue

        all_before_range = True

        for post in posts:
            post_top  = post.find("div", class_="posttop")
            post_date = _parse_date(post_top.text if post_top else "")

            if post_date is None:
                continue

            post_date_only = post_date.date()

            if post_date_only < start_date:
                continue  # puede haber otros posts en rango en esta página

            all_before_range = False

            if post_date_only <= end_date:
                post_text_div = post.find("div", class_="posttext")
                if not post_text_div:
                    continue
                texto_raw    = post_text_div.text.strip()
                texto_limpio = _limpiar_texto(texto_raw)
                if not texto_limpio:
                    continue

                # Evitar duplicados
                existe = conn.execute(SQL_EXISTS_MESSAGE, {
                    "id_t":            id_t,
                    "clean_message_m": texto_limpio[:500],
                    "date_m":          post_date,
                }).fetchone()

                if not existe:
                    try:
                        conn.execute(SQL_INSERT_MESSAGE, {
                            "id_t":            id_t,
                            "message_m":       texto_raw[:500],
                            "clean_message_m": texto_limpio[:500],
                            "date_m":          post_date,
                        })
                        inserted += 1
                    except Exception as e:
                        print(f"  [GameOver] Error insertando mensaje en {thread_id}: {e}")

        if all_before_range:
            break  # páginas anteriores son aún más viejas, no hace falta seguir

    return inserted


# ============================================================
# ENTRY POINT
# ============================================================

def fetch(start_date: date, end_date: date, config: dict) -> None:
    """
    Scrapea GameOver Uruguay en el rango [start_date, end_date]
    y guarda foros, threads y mensajes directo en la DB.

    config admite:
        forums         (list[int])  IDs de foros a procesar. [] = todos.
        delay_seconds  (float)      Pausa entre requests. Default: 0.5
        max_forum_pages (int)       Páginas del listado de hilos a escanear. Default: 5
    """
    delay           = config.get("delay_seconds", 0.1)
    max_forum_pages = config.get("max_forum_pages", 1)

    forum_ids = _get_forum_ids(config)
    print(f"[GameOver] {len(forum_ids)} foros a procesar (max {max_forum_pages} páginas c/u)")

    engine = create_engine(DATABASE_URL)
    total_mensajes = 0

    with engine.connect() as conn:
        now = datetime.now()

        for forum_id in forum_ids:
            forum_name = _get_forum_name(forum_id)
            print(f"\n[GameOver] Foro: {forum_name} ({forum_id})")

            # Upsert del foro en DB
            id_f = _upsert_forum(conn, forum_name, now)

            threads = _get_thread_ids_and_names(forum_id, delay, max_forum_pages)
            print(f"  → {len(threads)} hilos encontrados")

            for thread_id, thread_name in threads:
                n = _scrape_and_insert_thread(
                    conn, thread_id, thread_name,
                    id_f, start_date, end_date, delay
                )
                if n:
                    print(f"  ✅ {thread_name[:60]} → {n} mensajes insertados")
                time.sleep(delay)

            conn.commit()

        total_mensajes_row = conn.execute(text("SELECT COUNT(*) FROM messages")).fetchone()
        total_mensajes = total_mensajes_row[0] if total_mensajes_row else "?"

    print(f"\n[GameOver] Listo. Total mensajes en DB: {total_mensajes}")


# ============================================================
# USO DIRECTO
# ============================================================
if __name__ == "__main__":
    fetch(
        start_date = date(2024, 1, 1),
        end_date   = date(2025, 12, 31),
        config     = {
            "forums":          [],   # [] = todos; o ej: [42, 17]
            "delay_seconds":   0.1,
            "max_forum_pages": 1,
        }
    )