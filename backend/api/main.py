"""
API REST pública. Es lo único que el frontend consume.

Usa `db_manager` como librería (importada en este mismo proceso), no como
servicio: no hay HTTP entre la API y la base.

Por ahora solo lo mínimo para que la cadena funcione de punta a punta. Los
endpoints con estadísticas se suman cuando el frontend los necesite.
"""

from contextlib import asynccontextmanager
from datetime import time, date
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


@app.get("/social-media")
def listar_social_media(db: Session = Depends(get_db)):
    """
    Catálogo de redes sociales, usado por el frontend para armar el
    combobox de selección al crear un schedule (id_sm + name_sm).
    """
    filas = crud.listar_social_media(db)
    return [{"id_sm": f.id_sm, "name_sm": f.name_sm} for f in filas]


# ── Endpoints de Mensajes ──────────────────────────────────────────────────────

@app.get("/mensajes/conteo")
def contar_mensajes(
    fecha_inicio: Optional[date] = None,
    fecha_fin: Optional[date] = None,
    id_sm: Optional[int] = None,
    db: Session = Depends(get_db),
):
    """
    Cantidad de mensajes que cumplen el filtro de fecha y/o red social.
    Pensado para que el frontend muestre "hay N mensajes disponibles" antes
    de que el usuario dispare el muestreo, así puede ajustar el rango o la
    cantidad con esa información a la vista.
    """
    if fecha_inicio and fecha_fin and fecha_inicio > fecha_fin:
        raise HTTPException(status_code=400, detail="fecha_inicio no puede ser posterior a fecha_fin")
    total = crud.contar_mensajes_filtrados(db, fecha_inicio, fecha_fin, id_sm)
    return {"cantidad": total}


@app.get("/mensajes/muestreo")
def muestreo_mensajes(
    fecha_inicio: Optional[date] = None,
    fecha_fin: Optional[date] = None,
    id_sm: Optional[int] = None,
    cantidad: int = 50,
    db: Session = Depends(get_db),
):
    """
    Muestra aleatoria de mensajes filtrada por rango de fechas y/o red social.
    `cantidad` acotada a [1, 500] para no castigar la base con muestreos gigantes.
    """
    if cantidad < 1 or cantidad > 500:
        raise HTTPException(status_code=400, detail="cantidad debe estar entre 1 y 500")
    if fecha_inicio and fecha_fin and fecha_inicio > fecha_fin:
        raise HTTPException(status_code=400, detail="fecha_inicio no puede ser posterior a fecha_fin")
    filas = crud.muestrear_mensajes(db, fecha_inicio, fecha_fin, id_sm, cantidad)
    return [row._asdict() for row in filas]


@app.get("/mensajes/estadisticas/por-anio")
def estadisticas_mensajes_por_anio(
    id_sm: Optional[int] = None,
    fecha_inicio: Optional[date] = None,
    fecha_fin: Optional[date] = None,
    db: Session = Depends(get_db),
):
    """Cantidad de mensajes por año, opcionalmente filtrado por red social y/o franja de fechas."""
    if fecha_inicio and fecha_fin and fecha_inicio > fecha_fin:
        raise HTTPException(status_code=400, detail="fecha_inicio no puede ser posterior a fecha_fin")
    filas = crud.estadisticas_mensajes_por_anio(db, id_sm, fecha_inicio, fecha_fin)
    return [{"anio": int(row.anio), "cantidad": row.cantidad} for row in filas]


@app.get("/mensajes/estadisticas/por-red-social")
def estadisticas_mensajes_por_red_social(
    fecha_inicio: Optional[date] = None,
    fecha_fin: Optional[date] = None,
    db: Session = Depends(get_db),
):
    """Cantidad de mensajes por red social, opcionalmente acotada a una franja de fechas."""
    if fecha_inicio and fecha_fin and fecha_inicio > fecha_fin:
        raise HTTPException(status_code=400, detail="fecha_inicio no puede ser posterior a fecha_fin")
    filas = crud.estadisticas_mensajes_por_red_social(db, fecha_inicio, fecha_fin)
    return [row._asdict() for row in filas]


@app.get("/mensajes/estadisticas/por-foro")
def estadisticas_mensajes_por_foro(
    id_sm: int,
    fecha_inicio: Optional[date] = None,
    fecha_fin: Optional[date] = None,
    db: Session = Depends(get_db),
):
    """
    Cantidad de mensajes por foro dentro de una red social puntual,
    opcionalmente acotada a una franja de fechas. Es el "nivel de abajo" del
    gráfico de torta por red social: al elegir una red social específica,
    el frontend usa este endpoint para mostrar cómo se reparten sus
    mensajes entre sus distintos foros.
    """
    if fecha_inicio and fecha_fin and fecha_inicio > fecha_fin:
        raise HTTPException(status_code=400, detail="fecha_inicio no puede ser posterior a fecha_fin")
    filas = crud.estadisticas_mensajes_por_foro(db, id_sm, fecha_inicio, fecha_fin)
    return [row._asdict() for row in filas]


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