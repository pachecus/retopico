import os
import sys
from sqlalchemy import create_engine, text
from pathlib import Path
from dotenv import load_dotenv

load_dotenv()

# ============================================================
# CONFIGURACIÓN — ajustá estos valores antes de correr
# ============================================================
DB_USER     =  os.getenv('DB_USER')
DB_PASSWORD =  os.getenv('DB_PASSWORD')
DB_HOST     =  os.getenv('DB_HOST')
DB_PORT     =  os.getenv('DB_PORT')
DB_NAME     =  "social_media_db"

# Configura aquí tu cadena de conexión (usando el usuario root o uno con permisos para crear BD)
DATABASE_URL = f"mysql+pymysql://{DB_USER}:{DB_PASSWORD}@{DB_HOST}:{DB_PORT}/{DB_NAME}"
# Nota: Dejamos el final de la URL vacío (sin especificar BD) para poder listar y crear BDs libremente.

CORRECT_DIR = Path(__file__).parent
TXT_PATH = CORRECT_DIR / "INIT.sql"

try:
    engine = create_engine(DATABASE_URL)
    with open(TXT_PATH, "r", encoding="utf-8") as file:    
        content = file.read()    
        queries = [q.strip() for q in content.split(";") if q.strip()]
        with engine.begin() as conn:
            for query in queries:
                conn.execute(text(query))

except FileNotFoundError:
    print("¡Error! No se encontró el archivo INIT.sql")

except Exception as e:
    print(f"❌ Error de configuración o conexión: {e}")
    sys.exit(1)
