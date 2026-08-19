"""
API REST pública. Es lo único que el frontend consume.

Usa `db_manager` como librería (importada en este mismo proceso), no como
servicio: no hay HTTP entre la API y la base.

Por ahora solo lo mínimo para que la cadena funcione de punta a punta. Los
endpoints con estadísticas se suman cuando el frontend los necesite.
"""

from contextlib import asynccontextmanager
from datetime import time
from typing import Optional

from fastapi import FastAPI, Depends, HTTPException
from pydantic import BaseModel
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


def _serialize_temporal(value):
    """Normaliza fechas/horas sin asumir un tipo concreto del driver."""
    if value is None:
        return None
    return value.isoformat() if hasattr(value, "isoformat") else str(value)


def get_db():
    session = next(get_session())
    try:
        yield session
    finally:
        session.close()

# ── Schemas Pydantic ──────────────────────────────────────────────────────────

class ScheduleCreate(BaseModel):
    """Payload para crear un schedule nuevo."""
    id_sm: int
    service_s: str
    window_start_time_s: time
    enabled_s: bool = True
    status_s: Optional[str] = None


class ScheduleUpdate(BaseModel):
    """Payload para actualizar un schedule existente (todos los campos opcionales)."""
    service_s: Optional[str] = None
    enabled_s: Optional[bool] = None
    window_start_time_s: Optional[time] = None
    status_s: Optional[str] = None


# ── Endpoints generales ───────────────────────────────────────────────────────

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


@app.get("/schedules")
def schedules(db: Session = Depends(get_db)):
    """Lista de schedules usados por el orquestador."""
    items = crud.listar_schedules(db)
    return [
        {
            "id_schedule": item.id_schedule,
            "id_sm": item.id_sm,
            "service_s": item.service_s,
            "enabled_s": item.enabled_s,
            "window_start_time": _serialize_temporal(item.window_start_time),
            "last_run_s": _serialize_temporal(item.last_run_s),
            "status_s": item.status_s,
            "script_path": item.script_path,
        }
        for item in items
    ]

@app.get("/social-media")
def listar_social_media(db: Session = Depends(get_db)):
    """
    Catálogo de redes sociales, usado por el frontend para armar el
    combobox de selección al crear un schedule (id_sm + name_sm).
    """
    filas = crud.listar_social_media(db)
    return [{"id_sm": f.id_sm, "name_sm": f.name_sm} for f in filas]


# ── Endpoints de Schedule ─────────────────────────────────────────────────────

@app.get("/scheduler/jobs")
def listar_jobs(db: Session = Depends(get_db)):
    """Lista todos los schedules con el nombre de su red social."""
    filas = crud.listar_schedules(db)
    return [row._asdict() for row in filas]


@app.get("/scheduler/jobs/{id_schedule}")
def detalle_job(id_schedule: int, db: Session = Depends(get_db)):
    """Detalle de un schedule por su id."""
    fila = crud.obtener_schedule(db, id_schedule)
    if fila is None:
        raise HTTPException(status_code=404, detail=f"Schedule {id_schedule} no encontrado")
    return fila._asdict()


@app.post("/scheduler/jobs", status_code=201)
def crear_job(payload: ScheduleCreate, db: Session = Depends(get_db)):
    """Crea un schedule nuevo para una red social (id_sm debe ser único)."""
    try:
        nuevo = crud.crear_schedule(
            db,
            id_sm=payload.id_sm,
            service_s=payload.service_s,
            enabled_s=payload.enabled_s,
            window_start_time_s=payload.window_start_time_s,
            status_s=payload.status_s,
        )
        db.commit()
        return {"id_schedule": nuevo.id_schedule, "mensaje": "Schedule creado correctamente"}
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(e))


@app.patch("/scheduler/jobs/{id_schedule}")
def actualizar_job(id_schedule: int, payload: ScheduleUpdate, db: Session = Depends(get_db)):
    """Actualiza parcialmente un schedule existente."""
    campos = {k: v for k, v in payload.model_dump().items() if v is not None}
    if not campos:
        raise HTTPException(status_code=400, detail="No se enviaron campos para actualizar")
    try:
        actualizado = crud.actualizar_schedule(db, id_schedule, **campos)
        if actualizado is None:
            raise HTTPException(status_code=404, detail=f"Schedule {id_schedule} no encontrado")
        db.commit()
        return {"id_schedule": actualizado.id_schedule, "mensaje": "Schedule actualizado correctamente"}
    except HTTPException:
        raise
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(e))