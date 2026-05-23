import os
import requests
from bs4 import BeautifulSoup
import time
import re
from datetime import datetime
from sqlalchemy import create_engine, text
from dotenv import load_dotenv

load_dotenv()

# ============================================================
# CONFIGURACIÓN — ajustá estos valores antes de correr
# ============================================================
DB_USER     =  os.getenv('DB_USER')
DB_PASSWORD =  os.getenv('DB_PASSWORD')
DB_HOST     =  os.getenv('DB_HOST')
DB_PORT     =  os.getenv('DB_PORT')
DB_NAME     =  "social_media_db" # nombre que creaste con INIT.sql

# ID del foro y red social que ya existen en tu DB
# Revisalos con: SELECT * FROM forum; SELECT * FROM social_media;
ID_FORO     = 1  # <-- cambiá por el id_f real de tu tabla forum

# URL del hilo a scrapear
URL_HILO = "https://www.gameover.uy/archive/index.php/t-7754.html"

# ============================================================

DATABASE_URL = f"mysql+pymysql://{DB_USER}:{DB_PASSWORD}@{DB_HOST}:{DB_PORT}/{DB_NAME}"

headers = {
    'User-Agent': (
        'Mozilla/5.0 (Windows NT 10.0; Win64; x64) '
        'AppleWebKit/537.36 (KHTML, like Gecko) '
        'Chrome/120.0.0.0 Safari/537.36'
    )
}

INSERT_MENSAJE = text("""
    INSERT INTO messages (id_f, message_m, clean_message_m, date_m)
    VALUES (:id_f, :message_m, :clean_message_m, :date_m)
""")

def limpiar_texto(texto: str) -> str:
    """Eliminá saltos de línea múltiples y espacios extra."""
    return re.sub(r'\s+', ' ', texto).strip()

def parsear_fecha(texto_cabecera: str) -> datetime:
    """
    Extrae la fecha de la cabecera del post de GameOver.uy.
    El formato es: 'Usuario21-05-2015, 10:33 AM'
    (nombre de usuario pegado a la fecha, sin separador)
    Devuelve None si no puede parsear.
    """
    patron = r'(\d{2}-\d{2}-\d{4},\s*\d{1,2}:\d{2}\s*(?:AM|PM))'
    match = re.search(patron, texto_cabecera)
    if match:
        try:
            return datetime.strptime(match.group(1).strip(), "%d-%m-%Y, %I:%M %p")
        except ValueError:
            pass
    return None

def scrape_e_insertar(url_hilo: str, id_foro: int, engine):
    match = re.search(r'(t-\d+)', url_hilo)
    if not match:
        print("❌ No se pudo extraer un ID de hilo válido de la URL.")
        return

    id_hilo = match.group(1)
    print(f"=== Hilo: {id_hilo} | Foro ID: {id_foro} ===\n")

    pagina_actual = 1
    contador_total = 0
    contador_insertados = 0

    with engine.connect() as conn:
        while True:
            url = f"https://www.gameover.uy/archive/index.php/{id_hilo}-p-{pagina_actual}.html"
            print(f"📄 Leyendo: {url}")

            try:
                response = requests.get(url, headers=headers, timeout=10)
            except Exception as e:
                print(f"❌ Error de red en página {pagina_actual}: {e}")
                break

            if response.status_code == 404:
                print("🏁 404 recibido — fin del hilo.")
                break
            elif response.status_code != 200:
                print(f"🛑 Código {response.status_code} inesperado — deteniendo.")
                break

            soup = BeautifulSoup(response.text, 'html.parser')
            posts = soup.find_all('div', class_='post') or soup.find_all('div', class_='posttext')

            if not posts:
                print(f"🏁 Página {pagina_actual} sin mensajes — fin del hilo.")
                break

            for post in posts:
                contador_total += 1

                # — Cabecera (autor + fecha) —
                post_top = post.find('div', class_='posttop')
                cabecera = post_top.text.strip() if post_top else ""

                # — Texto del mensaje —
                post_text = post.find('div', class_='posttext')
                texto_raw = post_text.text.strip() if post_text else ""
                texto_limpio = limpiar_texto(texto_raw)

                # — Fecha —
                fecha = parsear_fecha(cabecera)
                fecha_str = fecha.strftime('%Y-%m-%d %H:%M') if fecha else "sin fecha"

                # — Insertar en DB —
                try:
                    conn.execute(INSERT_MENSAJE, {
                        "id_f":            id_foro,
                        "message_m":       texto_raw[:500],
                        "clean_message_m": texto_limpio[:500],
                        "date_m":          fecha,   # None → NULL en DB si no se parseó
                    })
                    contador_insertados += 1
                    print(f"  ✅ Msg #{contador_total} insertado ({fecha_str})")
                except Exception as e:
                    print(f"  ❌ Error insertando msg #{contador_total}: {e}")

            conn.commit()
            print(f"💾 Commit — página {pagina_actual} ({len(posts)} mensajes).\n")

            pagina_actual += 1
            time.sleep(2)  # cortesía al servidor

    print(f"\n[FIN] Mensajes scrapeados: {contador_total} | Insertados en DB: {contador_insertados}")


if __name__ == "__main__":
    print("🔌 Conectando a la base de datos...")
    try:
        engine = create_engine(DATABASE_URL)
        with engine.connect() as test_conn:
            test_conn.execute(text("SELECT 1"))
        print("✅ Conexión exitosa.\n")
    except Exception as e:
        print(f"❌ No se pudo conectar a la DB: {e}")
        exit(1)

    scrape_e_insertar(URL_HILO, ID_FORO, engine)