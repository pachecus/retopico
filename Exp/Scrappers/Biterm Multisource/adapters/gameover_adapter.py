import re
import time
import requests
from bs4 import BeautifulSoup
from datetime import date, datetime

BASE_URL = "https://www.gameover.uy/archive/index.php"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
}


def _parse_date(posttop_text: str) -> date | None:
    m = re.search(r'(\d{2}-\d{2}-\d{4})', posttop_text)
    if m:
        try:
            return datetime.strptime(m.group(1), "%d-%m-%Y").date()
        except ValueError:
            pass
    return None


def _get_forum_ids(config: dict) -> list[str]:
    forums = config.get("forums", [])
    if forums:
        return [f"f-{f}" for f in forums]

    # Sin IDs configurados → scrapear el índice (puede ser lento)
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


def _get_last_page(soup: BeautifulSoup, current_id: str) -> int:
    """Extrae el número de página más alto de los links de paginación."""
    max_page = 1
    for link in soup.find_all("a"):
        href = link.get("href", "")
        m = re.search(rf"{current_id}-p-(\d+)", href)
        if m:
            max_page = max(max_page, int(m.group(1)))
    return max_page


def _get_thread_ids(forum_id: str, delay: float, max_pages: int) -> list[str]:
    """Scrapea las primeras max_pages del foro (las más recientes)."""
    thread_ids, seen = [], set()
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
                    thread_ids.append(m.group(1))
                    found += 1
            if found == 0:
                break
            time.sleep(delay)
        except Exception as e:
            print(f"  [GameOver] Error obteniendo hilos de {forum_id} página {page}: {e}")
            break
    return thread_ids


def _get_thread_messages(thread_id: str, start_date: date,
                          end_date: date, delay: float) -> list[str]:
    # Primero obtenemos la página 1 para conocer la última página disponible
    try:
        r = requests.get(f"{BASE_URL}/{thread_id}-p-1.html", headers=HEADERS, timeout=10)
        if r.status_code != 200:
            return []
        soup = BeautifulSoup(r.text, "html.parser")
        last_page = _get_last_page(soup, thread_id)
    except Exception as e:
        print(f"  [GameOver] Error leyendo {thread_id} página 1: {e}")
        return []

    messages = []

    # Iteramos desde la última página hacia atrás (posts más recientes primero)
    for page in range(last_page, 0, -1):
        if page == 1:
            current_soup = soup  # ya la tenemos
        else:
            time.sleep(delay)
            try:
                r = requests.get(f"{BASE_URL}/{thread_id}-p-{page}.html", headers=HEADERS, timeout=10)
                if r.status_code != 200:
                    continue
                current_soup = BeautifulSoup(r.text, "html.parser")
            except Exception as e:
                print(f"  [GameOver] Error en hilo {thread_id} página {page}: {e}")
                continue

        posts = current_soup.find_all("div", class_="post") or current_soup.find_all("div", class_="posttext")
        if not posts:
            continue

        all_before_range = True
        for post in posts:
            post_top = post.find("div", class_="posttop")
            post_date = _parse_date(post_top.text if post_top else "")
            if post_date is None:
                continue

            if post_date < start_date:
                continue  # este post es viejo, pero puede haber otros en rango en la página

            all_before_range = False

            if post_date <= end_date:
                post_text = post.find("div", class_="posttext")
                if post_text:
                    text = post_text.text.strip()
                    if text:
                        messages.append(text)

        # Si toda la página es anterior a start_date, las páginas anteriores también lo son
        if all_before_range:
            break

    return messages


def fetch(start_date: date, end_date: date, config: dict) -> list[str]:
    delay           = config.get("delay_seconds", 0.5)
    max_forum_pages = config.get("max_forum_pages", 5)  # páginas del listado de hilos a escanear

    forum_ids = _get_forum_ids(config)
    print(f"  [GameOver] {len(forum_ids)} foros a procesar (max {max_forum_pages} páginas de listado c/u)")

    all_docs = []
    for forum_id in forum_ids:
        thread_ids = _get_thread_ids(forum_id, delay, max_forum_pages)
        print(f"  [GameOver] {forum_id}: {len(thread_ids)} hilos encontrados")

        for thread_id in thread_ids:
            msgs = _get_thread_messages(thread_id, start_date, end_date, delay)
            if msgs:
                print(f"  [GameOver] {thread_id} → {len(msgs)} mensajes")
                all_docs.extend(msgs)

    return all_docs
