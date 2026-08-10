"""
Configuración central de conexión a la base.
Cualquier módulo que necesite hablar con la DB importa `SessionLocal`
desde aquí, en vez de crear su propio engine.

Hay dos bases con el mismo esquema:

* **viva** (`DB_NAME`): la que el orquestador sigue llenando todos los días.
* **congelada** (`DB_NAME_FROZEN`): una foto de la viva en un momento dado.
  Sirve para experimentar con un corpus que no se mueve, así dos corridas del
  modelo son comparables entre sí. Los datos scrapeados quedan quietos, pero
  los derivados (`run`, `dynamic_topics`, `message_versions`) siguen creciendo.

Por defecto todo apunta a la viva. Para trabajar contra la congelada:

    from lib.db_manager.database import make_session_factory, DB_NAME_FROZEN
    SessionFrozen = make_session_factory(DB_NAME_FROZEN)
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
DB_NAME_FROZEN = os.getenv("DB_NAME_FROZEN", "social_media_db_frozen")


def build_url(db_name: str) -> str:
    """URL de conexión a una base puntual del mismo servidor."""
    return f"mysql+pymysql://{DB_USER}:{DB_PASSWORD}@{DB_HOST}:{DB_PORT}/{db_name}"


def make_session_factory(db_name: str):
    """Fábrica de sesiones apuntada a otra base (por ejemplo, la congelada)."""
    return sessionmaker(
        bind=create_engine(build_url(db_name), pool_pre_ping=True),
        autoflush=False,
        autocommit=False,
    )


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