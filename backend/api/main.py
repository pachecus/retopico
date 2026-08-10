"""
API REST pública. Es lo único que el frontend consume.

Usa `db_manager` como librería (importada en este mismo proceso), no como
servicio: no hay HTTP entre la API y la base.

Por ahora solo lo mínimo para que la cadena funcione de punta a punta. Los
endpoints con estadísticas se suman cuando el frontend los necesite.
"""

from contextlib import asynccontextmanager

from fastapi import FastAPI, Depends
from sqlalchemy.orm import Session
from sqlalchemy import text

from lib.db_manager.database import get_session, check_connection, engine
from lib.db_manager import crud


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Falla rápido si la base no está accesible, en vez de arrancar y contestar
    500 en cada request."""
    check_connection()
    yield


app = FastAPI(title="uy-social-topic-modeling API", version="0.1.0", lifespan=lifespan)


def get_db():
    session = next(get_session())
    try:
        yield session
    finally:
        session.close()


@app.get("/health")
def health():
    """
    Estado del servicio. Además del propio proceso, intenta una conexión real
    a la base (SELECT 1) para que se note enseguida si el problema es la base
    y no la app en sí.
    """
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        return {"status": "ok", "database": "connected"}
    except Exception as e:
        return {"status": "degraded", "database": "disconnected", "error": str(e)}


@app.get("/resumen")
def resumen(db: Session = Depends(get_db)):
    """Totales por tabla."""
    return crud.contar_registros(db)
