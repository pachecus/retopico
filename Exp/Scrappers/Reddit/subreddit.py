import requests
from datetime import datetime

headers = {"User-Agent": "script-tesis/1.0"}

response = requests.get(
    "https://www.reddit.com/r/uruguay/hot.json?limit=10",
    headers=headers
)

data = response.json()

print(f"--- Tópicos destacados en r/uruguay ({datetime.now().date()}) ---\n")

for post in data["data"]["children"]:
    p = post["data"]
    fecha = datetime.fromtimestamp(p["created_utc"]).strftime("%d/%m/%Y %H:%M")
    print(f"Título: {p['title']}")
    print(f"Fecha: {fecha}")
    print(f"Score: {p['score']} | Comentarios: {p['num_comments']}")
    print(f"Link: https://www.reddit.com{p['permalink']}")
    print("-" * 30)