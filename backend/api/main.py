"""
API REST pública. Es lo único que el frontend consume.

Usa `db_manager` como librería (importada en este mismo proceso), no como
servicio: no hay HTTP entre la API y la base.

Por ahora solo lo mínimo para que la cadena funcione de punta a punta. Los
endpoints con estadísticas se suman cuando el frontend los necesite.
"""

from contextlib import asynccontextmanager
from datetime import time
from typing import Any, Optional

from fastapi import FastAPI, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session
from sqlalchemy import text

from lib.db_manager.database import get_session, check_connection, engine
from lib.db_manager import crud
from lib import joblog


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


class SnapshotCreate(BaseModel):
    """Payload para fijar un corte del corpus. El límite y la cantidad no se
    piden: los resuelve la base en el momento."""
    name_ss: str
    desc_ss: Optional[str] = None


class RunCreate(BaseModel):
    """Payload para encolar una corrida.

    `status_r` no se acepta a propósito: una corrida nueva siempre nace en READY.
    Dejar que el cliente elija el estado sería dejarlo encolar algo que el
    orquestador nunca va a levantar.
    """
    id_pp: int
    id_mdl: Optional[int] = None
    id_ss: Optional[int] = None
    id_u: Optional[int] = None
    desc_r: Optional[str] = None
    params_r: Optional[dict[str, Any]] = None


def _run_a_dict(run) -> dict:
    """Una corrida como la ve el frontend.

    Van los ids **y** los nombres: los ids porque el frontend los necesita para
    los combos y los links, los nombres porque son lo único que se muestra. Un
    `id_pp: 1` no le dice nada a nadie; `legacy-preclean` sí.
    """
    return {
        "id_r": run.id_r,
        "id_pp": run.id_pp,
        "id_mdl": run.id_mdl,
        "id_ss": run.id_ss,
        "id_u": run.id_u,
        "pipeline": run.preprocessing_pipeline_1.name_pp if run.preprocessing_pipeline_1 else None,
        "modelo": run.model_1.name_mdl if run.model_1 else None,
        "snapshot": run.snapshot_1.name_ss if run.snapshot_1 else None,
        "usuario": run.user_1.name_u if run.user_1 else None,
        "date_r": run.date_r,
        "desc_r": run.desc_r,
        "topic_qtty_r": run.topic_qtty_r,
        "params_r": run.params_r,
        "status_r": run.status_r,
        # El tipo de corrida es implícito: sin modelo, es sólo preprocesamiento.
        "tipo": "preprocesamiento" if run.id_mdl is None else "modelo",
    }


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


@app.get("/preprocessing-pipelines")
def listar_pipelines(db: Session = Depends(get_db)):
    """Catálogo de pipelines de preprocesamiento, para el combo de encolar."""
    return [
        {"id_pp": p.id_pp, "name_pp": p.name_pp, "desc_pp": p.desc_pp}
        for p in crud.listar_pipelines(db)
    ]


@app.get("/models")
def listar_modelos(db: Session = Depends(get_db)):
    """Catálogo de modelos de tópicos, para el combo de encolar."""
    return [
        {"id_mdl": m.id_mdl, "name_mdl": m.name_mdl, "desc_mdl": m.desc_mdl}
        for m in crud.listar_modelos(db)
    ]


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


@app.get("/scheduler/jobs/{id_schedule}/logs")
def listar_logs_de_job(id_schedule: int):
    """
    Corridas registradas de un schedule, de la más reciente a la más vieja.

    No consulta la base: los logs son archivos en el volumen compartido. Un job
    puede tener corridas registradas y no existir más en `schedule`, o al revés.
    """
    return joblog.listar_logs("scraping", prefijo=joblog.prefijo_schedule(id_schedule))


@app.get("/scheduler/jobs/{id_schedule}/logs/{nombre}")
def leer_log_de_job(id_schedule: int, nombre: str):
    """Las líneas de una corrida puntual de un schedule."""
    esperado = joblog.prefijo_schedule(id_schedule)
    if not nombre.startswith(esperado):
        raise HTTPException(
            status_code=404,
            detail=f"La corrida '{nombre}' no pertenece al schedule {id_schedule}",
        )
    try:
        return {"nombre": nombre, "lineas": joblog.leer_log("scraping", nombre)}
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail=f"No hay log para la corrida '{nombre}'")
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


# ── Endpoints de Snapshot ─────────────────────────────────────────────────────

@app.get("/snapshots")
def listar_snapshots(db: Session = Depends(get_db)):
    """Cortes del corpus registrados, del más reciente al más viejo."""
    return crud.listar_snapshots(db)


@app.post("/snapshots", status_code=201)
def crear_snapshot(payload: SnapshotCreate, db: Session = Depends(get_db)):
    """
    Fija un corte reproducible del corpus.

    Tarda unos segundos: cuenta los mensajes una sola vez para no tener que
    barrer la tabla en cada listado posterior.
    """
    try:
        nuevo = crud.crear_snapshot(db, name_ss=payload.name_ss, desc_ss=payload.desc_ss)
        db.commit()
        return {
            "id_ss": nuevo.id_ss,
            "max_id_m_ss": nuevo.max_id_m_ss,
            "msg_qtty_ss": nuevo.msg_qtty_ss,
            "mensaje": "Snapshot creado correctamente",
        }
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(e))


# ── Endpoints de Run ──────────────────────────────────────────────────────────

@app.get("/runs")
def listar_runs(db: Session = Depends(get_db)):
    """La cola de corridas, de la más nueva a la más vieja."""
    return [_run_a_dict(r) for r in crud.listar_runs(db)]


@app.get("/runs/{id_r}")
def detalle_run(id_r: int, db: Session = Depends(get_db)):
    """Detalle de una corrida por su id."""
    run = crud.obtener_run(db, id_r)
    if run is None:
        raise HTTPException(status_code=404, detail=f"Run {id_r} no encontrado")
    return _run_a_dict(run)


@app.post("/runs", status_code=201)
def crear_run(payload: RunCreate, db: Session = Depends(get_db)):
    """
    Encola una corrida. Nace en READY y el orquestador de procesamiento la
    levanta en su próximo ciclo — la API no espera a que termine.
    """
    try:
        nuevo = crud.crear_run(
            db,
            id_pp=payload.id_pp,
            id_mdl=payload.id_mdl,
            id_ss=payload.id_ss,
            id_u=payload.id_u,
            desc_r=payload.desc_r,
            params_r=payload.params_r,
        )
        db.commit()
        return {"id_r": nuevo.id_r, "mensaje": "Run encolado correctamente"}
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(e))


@app.get("/runs/{id_r}/log")
def leer_log_de_run(id_r: int):
    """
    Las líneas del log de una corrida. Un run tiene exactamente uno.

    Devuelve 404 mientras el run está encolado y todavía no arrancó: el archivo
    recién existe cuando el orquestador lo levanta.
    """
    nombre = joblog.nombre_corrida_run(id_r)
    try:
        return {"nombre": nombre, "lineas": joblog.leer_log("processing", nombre)}
    except FileNotFoundError:
        raise HTTPException(
            status_code=404,
            detail=f"El run {id_r} todavía no tiene log: no empezó a ejecutarse",
        )