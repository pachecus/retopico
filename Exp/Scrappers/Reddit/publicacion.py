import requests
from datetime import datetime

headers = {"User-Agent": "script-tesis/1.0"}

POST_URL = "https://www.reddit.com/r/uruguay/comments/1t6apn8/es_mi_hijo_abordaron_a_mujer_en_parque_rodo_y.json"

response = requests.get(POST_URL, headers=headers)
data = response.json()

# ---- Info del post principal ----
post = data[0]["data"]["children"][0]["data"]
fecha_post = datetime.fromtimestamp(post["created_utc"]).strftime("%d/%m/%Y %H:%M")

print(f"POST: {post['title']}")
print(f"Fecha: {fecha_post}")
print(f"Score: {post['score']} | Comentarios: {post['num_comments']}")
print(f"Texto: {post.get('selftext', '(sin texto)')}")
print("=" * 50)

# ---- Función recursiva para imprimir comentarios ----
def imprimir_comentarios(comentarios, nivel=0):
    for item in comentarios:
        if item["kind"] != "t1":
            continue
        
        c = item["data"]
        indent = "  " * nivel
        fecha = datetime.fromtimestamp(c["created_utc"]).strftime("%d/%m/%Y %H:%M")
        print(f"{indent}💬 [{c['score']} pts] {c['author']} ({fecha}): {c['body'][:200]}")
        
        replies = c.get("replies")
        if replies and isinstance(replies, dict):
            imprimir_comentarios(replies["data"]["children"], nivel + 1)

# ---- Comentarios ----
comentarios = data[1]["data"]["children"]
print(f"\n--- Comentarios ({datetime.now().date()}) ---\n")
imprimir_comentarios(comentarios)