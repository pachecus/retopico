"""
Configuración central de conexión a la base.
Cualquier módulo que necesite hablar con la DB importa `SessionLocal`
desde aquí, en vez de crear su propio engine.

**Hay una sola base.** Un corpus reproducible ya no es una segunda base con una
copia del corpus, sino un corte lógico sobre ésta: la tabla `snapshot` guarda un
`max_id_m_ss` y los experimentos filtran por él. Ver `crud.crear_snapshot()`.
"""

import os
import sys

from dotenv import load_dotenv
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

load_dotenv()

DB_USER = os.getenv("DB_USER")
DB_PASSWORD = os.getenv("DB_PASSWORD")
DB_HOST = os.getenv("DB_HOST")
DB_PORT = os.getenv("DB_PORT")
DB_NAME = os.getenv("DB_NAME", "social_media_db")


def build_url(db_name: str) -> str:
    """URL de conexión a una base puntual del mismo servidor."""
    return f"mysql+pymysql://{DB_USER}:{DB_PASSWORD}@{DB_HOST}:{DB_PORT}/{db_name}"


DATABASE_URL = build_url(DB_NAME)

engine = create_engine(DATABASE_URL, pool_pre_ping=True)
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)


def check_connection():
    """Falla rápido si la DB no está accesible al arrancar el servicio."""
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    except Exception as e:
        print(f"❌ Error de configuración o conexión: {e}")
        sys.exit(1)


def get_session():
    """
    Generador de sesión, pensado para usar con `with` o en un
    request handler de Flask con teardown automático:

        session = next(get_session())
        try:
            ...
        finally:
            session.close()
    """
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()