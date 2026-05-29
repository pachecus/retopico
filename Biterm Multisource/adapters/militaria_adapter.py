import re
import time
import requests
from bs4 import BeautifulSoup
from datetime import date, datetime

BASE_URL = "http://www.uruguaymilitaria.com/Foro/archive/index.php"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
}
_DATE_FORMATS = [
    "%m-%d-%Y, %I:%M %p",   # MyBB US default: "05-28-2026, 10:30 AM"
    "%d-%m-%Y, %H:%M",       # Europeo 24h
    "%d-%m-%Y",
    "%m-%d-%Y",
    "%Y-%m-%d",
]


def _parse_date(raw: str) -> date | None:
    raw = raw.strip()
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(raw, fmt).date()
        except ValueError:
            continue
    m = re.search(r'(\d{2}[-/]\d{2}[-/]\d{4})', raw)
    if m:
        normalized = m.group(1).replace("/", "-")
        for fmt in ("%d-%m-%Y", "%m-%d-%Y"):
            try:
                return datetime.strptime(normalized, fmt).date()
            except ValueError:
                continue
    return None


def _has_next_page(html_text: str, next_page: int) -> bool:
    return '<div class="multipage">' in html_text and f"-{next_page}.html" in html_text


def _get_forum_ids(config: dict) -> list[str]:
    forums = config.get("forums", [])
    if forums:
        return [f"forum-{f}" for f in forums]

    print("  [Militaria] forums: [] — scrapeando índice completo")
    try:
        r = requests.get(BASE_URL, headers=HEADERS, timeout=10)
        soup = BeautifulSoup(r.text, "html.parser")
        ids, seen = [], set()
        for link in soup.find_all("a"):
            href = link.get("href", "")
            m = re.search(r"(forum-\d+)", href)
            if m and m.group(1) not in seen:
                seen.add(m.group(1))
                ids.append(m.group(1))
        return ids
    except Exception as e:
        print(f"  [Militaria] Error obteniendo índice de foros: {e}")
        return []


def _get_thread_ids(forum_id: str, max_pages: int, delay: float) -> list[str]:
    thread_ids, seen = [], set()
    for page in range(1, max_pages + 1):
        url = f"{BASE_URL}?{forum_id}.html" if page == 1 else f"{BASE_URL}?{forum_id}-{page}.html"
        try:
            r = requests.get(url, headers=HEADERS, timeout=10)
            if r.status_code != 200:
                break
            soup = BeautifulSoup(r.text, "html.parser")
            found = 0
            for link in soup.find_all("a"):
                href = link.get("href", "")
                m = re.search(r"(thread-\d+)", href)
                if m and m.group(1) not in seen:
                    seen.add(m.group(1))
                    thread_ids.append(m.group(1))
                    found += 1
            if found == 0 or not _has_next_page(r.text, page + 1):
                break
            time.sleep(delay)
        except Exception as e:
            print(f"  [Militaria] Error obteniendo hilos de {forum_id} página {page}: {e}")
            break
    return thread_ids


def _get_messages(thread_id: str, start_date: date, end_date: date, delay: float) -> list[str]:
    messages = []
    page = 1
    while True:
        url = f"{BASE_URL}?{thread_id}.html" if page == 1 else f"{BASE_URL}?{thread_id}-{page}.html"
        try:
            r = requests.get(url, headers=HEADERS, timeout=10)
            if r.status_code != 200:
                break
            soup = BeautifulSoup(r.text, "html.parser")
            posts = soup.find_all("div", class_="post")
            if not posts:
                break
            for post in posts:
                msg_div = post.find("div", class_="message")
                if not msg_div:
                    continue
                text = msg_div.text.strip()
                if not text:
                    continue

                fecha_div = post.find("div", class_="dateline")
                raw_date = fecha_div.text.strip() if fecha_div else ""
                post_date = _parse_date(raw_date)

                if post_date is None:
                    if raw_date:
                        print(f"  [Militaria] Fecha no reconocida: '{raw_date}' en {thread_id}")
                    messages.append(text)  # incluir si no se puede parsear la fecha
                elif start_date <= post_date <= end_date:
                    messages.append(text)

            if not _has_next_page(r.text, page + 1):
                break
            page += 1
            time.sleep(delay)
        except Exception as e:
            print(f"  [Militaria] Error en hilo {thread_id} página {page}: {e}")
            break
    return messages


def fetch(start_date: date, end_date: date, config: dict) -> list[str]:
    delay       = config.get("delay_seconds", 2.0)
    max_pages   = config.get("max_forum_pages", 3)
    max_threads = config.get("max_threads", 200)

    print("  [Militaria] Descubriendo foros en el índice...")
    forum_ids = _get_forum_ids(config)
    print(f"  [Militaria] {len(forum_ids)} foros encontrados")

    all_docs = []
    threads_processed = 0

    for forum_id in forum_ids:
        thread_ids = _get_thread_ids(forum_id, max_pages, delay)
        print(f"  [Militaria] Foro {forum_id} → {len(thread_ids)} hilos")

        for thread_id in thread_ids:
            if threads_processed >= max_threads:
                break
            msgs = _get_messages(thread_id, start_date, end_date, delay)
            if msgs:
                print(f"  [Militaria] Hilo {thread_id} → {len(msgs)} mensajes en rango")
                all_docs.extend(msgs)
            threads_processed += 1

        if threads_processed >= max_threads:
            print(f"  [Militaria] Límite de {max_threads} hilos alcanzado")
            break

    return all_docs
