import re
import html
import time
import requests
from datetime import date, datetime, timezone, timedelta

BASE_URL = "https://forobolso.uy/foro"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Accept": "application/json",
}
UY_TZ = timezone(timedelta(hours=-3))
POSTS_POR_PAGINA = 20


def _get_json(url: str, retries: int = 3) -> dict | None:
    """GET con reintentos exponenciales ante respuestas vacías o errores de red."""
    for attempt in range(retries):
        try:
            r = requests.get(url, headers=HEADERS, timeout=15)
            return r.json()
        except Exception:
            if attempt < retries - 1:
                wait = 3 * (attempt + 1)  # 3s, 6s
                time.sleep(wait)
    return None


def _limpiar_html(texto):
    texto = html.unescape(texto or "")
    texto = re.sub(r"<[^>]+>", " ", texto)
    texto = re.sub(r"@\s*\S+", "", texto)
    return re.sub(r"\s+", " ", texto).strip()


def _get_topics_activos(start_date: date, delay: float) -> list[dict]:
    """Devuelve topics con al menos un post dentro o después de start_date."""
    topics = []
    page = 1
    while True:
        data = _get_json(f"{BASE_URL}/api/recent?page={page}")
        if data is None:
            print(f"  [Forobolso] No se pudo obtener /api/recent página {page}, abortando.")
            break
        batch = data.get("topics", [])
        if not batch:
            break
        for t in batch:
            ultimo_dt = datetime.fromisoformat(
                t["lastposttimeISO"].replace("Z", "+00:00")
            ).astimezone(UY_TZ)
            # La lista viene ordenada por actividad reciente; cuando el último post
            # de un topic es anterior a start_date, todos los siguientes también lo son.
            if ultimo_dt.date() < start_date:
                return topics
            topics.append({
                "tid": t["tid"],
                "title": t["title"],
            })
        pagination = data.get("pagination", {})
        if page >= pagination.get("pageCount", 1):
            break
        page += 1
        time.sleep(delay)
    return topics


def _get_comentarios_en_rango(tid: int, titulo: str, start_date: date,
                               end_date: date, delay: float) -> list[str]:
    """
    Extrae posts del topic cuya fecha cae en [start_date, end_date].
    Itera páginas de más reciente a más antigua y para cuando llega antes de start_date.
    """
    data_p1 = _get_json(f"{BASE_URL}/api/topic/{tid}?page=1")
    if data_p1 is None:
        print(f"  [Forobolso] No se pudo obtener topic {tid} página 1, saltando.")
        return []
    postcount = data_p1.get("postcount", 0)
    total_pages = max(1, -(-postcount // POSTS_POR_PAGINA))  # ceil division

    comentarios = []
    for page in range(total_pages, 0, -1):
        if page > 1:
            time.sleep(delay)
            data = _get_json(f"{BASE_URL}/api/topic/{tid}?page={page}")
            if data is None:
                print(f"  [Forobolso] No se pudo obtener topic {tid} página {page}, saltando página.")
                break
        else:
            data = data_p1

        posts = data.get("posts", [])
        encontro_anterior = False
        for p in posts:
            ts = datetime.fromisoformat(
                p["timestampISO"].replace("Z", "+00:00")
            ).astimezone(UY_TZ)
            post_date = ts.date()

            if post_date < start_date:
                encontro_anterior = True
            elif start_date <= post_date <= end_date:
                texto = _limpiar_html(p.get("content", ""))
                if texto:
                    comentarios.append(texto)

        # Si esta página ya tiene posts anteriores a start_date, las anteriores también
        if encontro_anterior:
            break

    return comentarios


def fetch(start_date: date, end_date: date, config: dict) -> list[str]:
    delay = config.get("delay_seconds", 0.3)

    topics = _get_topics_activos(start_date, delay)
    print(f"  [Forobolso] {len(topics)} topics activos en el rango")

    all_docs = []
    for t in topics:
        try:
            comentarios = _get_comentarios_en_rango(
                t["tid"], t["title"], start_date, end_date, delay
            )
        except Exception as e:
            print(f"  [Forobolso] Error en topic '{t['title'][:40]}': {e}")
            continue
        if comentarios:
            print(f"  [Forobolso] '{t['title'][:55]}' → {len(comentarios)} posts")
            all_docs.extend(comentarios)
        time.sleep(delay)

    return all_docs
