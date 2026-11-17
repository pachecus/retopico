"""Runs: la cola de tareas, su cobertura, su log y su progreso."""

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from lib import joblog
from lib.db_manager import crud
from lib.dominio import params_run
from lib.db_manager.models import ModelInstance

from alcance import _cobertura_de_run
from dependencias import get_db
from schemas import RunCreate
from serializadores import _run_a_dict
from validaciones import _validar_filtros_mensajes, _validar_foros_de_run

router = APIRouter()


@router.get("/runs")
def listar_runs(db: Session = Depends(get_db)):
    """La cola de corridas, de la más nueva a la más vieja."""
    return [_run_a_dict(r) for r in crud.listar_runs(db)]


@router.get("/runs/{id_r}")
def detalle_run(id_r: int, db: Session = Depends(get_db)):
    """Detalle de una corrida por su id."""
    run = crud.obtener_run(db, id_r)
    if run is None:
        raise HTTPException(status_code=404, detail=f"Run {id_r} no encontrado")
    return _run_a_dict(run)


@router.post("/runs", status_code=201)
def crear_run(payload: RunCreate, db: Session = Depends(get_db)):
    """Encola una corrida. La API no espera a que termine."""
    # Afuera del try: el `except Exception` de abajo convertiría el 400 en
    # otro 400 con el detalle aplanado a string.
    params = payload.params_r or {}
    _validar_filtros_mensajes(None, None, params_run.prob_min(params), params_run.prob_max(params))
    _validar_foros_de_run(db, params)
    try:
        if payload.is_training_r and payload.id_mi is not None:
            instancia = db.get(ModelInstance, payload.id_mi)
            if instancia and instancia.training_run_1:
                raise HTTPException(status_code=400, detail="La instancia de modelo ya posee un entrenamiento previo. Solo se permiten corridas de inferencia.")

        nuevo = crud.crear_run(
            db,
            id_pp=payload.id_pp,
            id_mi=payload.id_mi,
            id_ss=payload.id_ss,
            id_u=payload.id_u,
            desc_r=payload.desc_r,
            params_r=payload.params_r,
            is_training_r=payload.is_training_r,
            for_cluster=payload.for_cluster,
        )
        db.commit()
        return {"id_r": nuevo.id_r, "mensaje": "Run encolado correctamente"}
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(e))


@router.post("/runs/{id_r}/reintentar")
def reintentar_run(id_r: int, db: Session = Depends(get_db)):
    """Reencola un run que terminó en ERROR: lo vuelve a READY para que el
    orquestador lo retome en su próximo ciclo."""
    try:
        actualizado = crud.reintentar_run(db, id_r)
        if actualizado is None:
            raise HTTPException(status_code=404, detail=f"Run {id_r} no encontrado")
        db.commit()
        return {"id_r": actualizado.id_r, "mensaje": "Run reencolado correctamente"}
    except HTTPException:
        raise
    except ValueError as e:
        db.rollback()
        raise HTTPException(status_code=409, detail=str(e))
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(e))


@router.post("/runs/{id_r}/interrupt")
def interrupt_run(id_r: int, db: Session = Depends(get_db)):
    """Saca de la cola un run en READY: lo pasa a INTERRUPTED. Vuelve con
    `/reintentar`."""
    if crud.obtener_run(db, id_r) is None:
        raise HTTPException(status_code=404, detail=f"Run {id_r} no encontrado")
    if not crud.interrupt_run(db, id_r):
        raise HTTPException(
            status_code=409,
            detail=f"El run {id_r} ya no está en READY: puede que el orquestador lo haya tomado",
        )
    db.commit()
    return {"id_r": id_r, "mensaje": "Run interrumpido"}


@router.delete("/runs/{id_r}")
def delete_run(id_r: int, db: Session = Depends(get_db)):
    """Borra un run en INTERRUPTED o ERROR que no tenga resultados."""
    try:
        crud.delete_run(db, id_r)
        db.commit()
        return {"id_r": id_r, "mensaje": "Run borrado"}
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except ValueError as e:
        db.rollback()
        raise HTTPException(status_code=409, detail=str(e))
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(e))


@router.get("/runs/{id_r}/cobertura")
def cobertura_run(id_r: int, db: Session = Depends(get_db)):
    """
    Para saber qué llevar al cluster: con `completo`, los textos limpios; si no,
    los mensajes crudos para preprocesar allá. En rangos grandes tarda: pedirlo a
    demanda, no en cada refresco.
    """
    run = crud.obtener_run(db, id_r)
    if run is None:
        raise HTTPException(status_code=404, detail=f"Run {id_r} no encontrado")
    return {"id_r": id_r, **_cobertura_de_run(db, run)}


@router.get("/runs/{id_r}/log")
def leer_log_de_run(id_r: int):
    """El log de una corrida. 404 mientras no arrancó: el archivo recién existe
    cuando el orquestador la levanta."""
    nombre = joblog.nombre_corrida_run(id_r)
    try:
        return {"nombre": nombre, "lineas": joblog.leer_log("processing", nombre)}
    except FileNotFoundError:
        raise HTTPException(
            status_code=404,
            detail=f"El run {id_r} todavía no tiene log: no empezó a ejecutarse",
        )


@router.get("/runs/{id_r}/progress")
def run_progress(id_r: int):
    """Fase, avance y tiempo restante de una corrida, leídos de su log (ver
    `joblog.summarize_progress`). 404 mientras no arrancó, igual que `/log`."""
    try:
        lines = joblog.leer_log("processing", joblog.nombre_corrida_run(id_r))
    except FileNotFoundError:
        raise HTTPException(
            status_code=404,
            detail=f"El run {id_r} todavía no tiene log: no empezó a ejecutarse",
        )
    return joblog.summarize_progress(lines)
