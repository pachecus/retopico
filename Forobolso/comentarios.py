import requests
import re
import html
import time
from datetime import datetime, timezone, timedelta, date

BASE_URL = "https://forobolso.uy/foro"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
    "Accept": "application/json",
}
UY_TZ = timezone(timedelta(hours=-3))
POSTS_POR_PAGINA = 20


def limpiar_html(texto):
    texto = html.unescape(texto or "")
    texto = re.sub(r"<[^>]+>", " ", texto)
    texto = re.sub(r"@\s*\S+", "", texto)
    return re.sub(r"\s+", " ", texto).strip()


def hoy_uy():
    return datetime.now(UY_TZ).date()


def get_topics_activos(target_date):
    """Devuelve los topics que tuvieron al menos un post en target_date."""
    topics = []
    page = 1
    while True:
        r = requests.get(f"{BASE_URL}/api/recent?page={page}", headers=HEADERS, timeout=15)
        data = r.json()
        batch = data.get("topics", [])
        if not batch:
            break
        for t in batch:
            ultimo_dt = datetime.fromisoformat(
                t["lastposttimeISO"].replace("Z", "+00:00")
            ).astimezone(UY_TZ)
            # La lista viene ordenada por actividad reciente; si el último post
            # ya es de antes de hoy, no hay más topics relevantes.
            if ultimo_dt.date() < target_date:
                return topics
            topics.append({
                "tid": t["tid"],
                "title": t["title"],
                "category": t.get("category", {}).get("name", "Desconocido"),
            })
        pagination = data.get("pagination", {})
        if page >= pagination.get("pageCount", 1):
            break
        page += 1
        time.sleep(0.3)
    return topics


def get_comentarios_del_dia(tid, titulo, target_date):
    """
    Extrae todos los posts de target_date del topic.
    Arranca desde la última página hacia atrás para no recorrer todo el historial.
    """
    r = requests.get(f"{BASE_URL}/api/topic/{tid}?page=1", headers=HEADERS, timeout=15)
    data_p1 = r.json()
    postcount = data_p1.get("postcount", 0)
    total_pages = max(1, -(-postcount // POSTS_POR_PAGINA))  # ceil division

    comentarios = []
    for page in range(total_pages, 0, -1):
        if page > 1:
            time.sleep(0.3)
            r = requests.get(
                f"{BASE_URL}/api/topic/{tid}?page={page}", headers=HEADERS, timeout=15
            )
            data = r.json()
        else:
            data = data_p1

        posts = data.get("posts", [])
        hubo_hoy = False
        for p in posts:
            ts = datetime.fromisoformat(
                p["timestampISO"].replace("Z", "+00:00")
            ).astimezone(UY_TZ)
            if ts.date() == target_date:
                hubo_hoy = True
                comentarios.append({
                    "foro": titulo,
                    "fecha": ts.strftime("%d/%m/%Y %H:%M"),
                    "mensaje": limpiar_html(p.get("content", "")),
                })
        if not hubo_hoy:
            break  # página sin posts de hoy → no tiene sentido seguir hacia atrás

    return comentarios


# --- EJECUCIÓN ---
# 
target = hoy_uy()
target = date(2026, 5, 10)
print(f"--- Comentarios de ForoBolso del {target.strftime('%d/%m/%Y')} ---\n")

topics = get_topics_activos(target)

todos = []
for t in topics:
    posts = get_comentarios_del_dia(t["tid"], t["title"], target)
    todos.extend(posts)
    time.sleep(0.3)

topics_con_posts = len({c["foro"] for c in todos})
print(f"Topics con comentarios: {topics_con_posts}\n")

todos.sort(key=lambda x: x["fecha"])

print(f"\nTotal comentarios: {len(todos)}\n")
print("=" * 60)
for c in todos:
    print(f"[{c['fecha']}] [{c['foro']}]")
    print(c["mensaje"][:400])
    print("-" * 40)

# Opcional: guardar como CSV
import pandas as pd
pd.DataFrame(todos).to_csv(f"forobolso_{target.isoformat()}.csv", index=False)
