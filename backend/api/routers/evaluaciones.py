"""Evaluaciones: el catálogo de métodos y la cola."""

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from lib.db_manager import crud

from dependencias import get_db
from schemas import EvaluationCreate
from lib.dominio.estados import FINISHED

router = APIRouter()


# La tabla `evaluation` es otra cola del orquestador de procesamiento: acá sólo
# se encola y se lee. El cálculo lo hace `lib/evaluation` desde el orquestador.
@router.get("/evaluation-methods")
def list_evaluation_methods(db: Session = Depends(get_db)):
    """Catálogo de métodos de evaluación."""
    return [
        {"id_em": m.id_em, "name_em": m.name_em, "desc_em": m.desc_em}
        for m in crud.list_evaluation_methods(db)
    ]


@router.get("/evaluations")
def list_all_evaluations(db: Session = Depends(get_db)):
    """Las evaluaciones de todos los runs, con el resultado global y no el
    detalle: `source_flow` guarda conteos por tópico y por foro, y la vista
    de conjunto no los necesita. El detalle sigue en `/runs/{id_r}/evaluations`."""
    return [
        {
            "id_r": ev.id_r,
            "id_em": ev.id_em,
            "name_em": ev.evaluation_method_1.name_em,
            "status_ev": ev.status_ev,
            "global": (ev.results_ev or {}).get("global"),
            "error": (ev.results_ev or {}).get("error"),
        }
        for ev in crud.list_all_evaluations(db)
    ]


@router.get("/runs/{id_r}/evaluations")
def list_run_evaluations(id_r: int, db: Session = Depends(get_db)):
    """Las evaluaciones de un run, con su estado y su resultado."""
    if crud.obtener_run(db, id_r) is None:
        raise HTTPException(status_code=404, detail=f"Run {id_r} no encontrado")
    return [
        {
            "id_em": ev.id_em,
            "name_em": ev.evaluation_method_1.name_em,
            "status_ev": ev.status_ev,
            "results_ev": ev.results_ev,
        }
        for ev in crud.list_evaluations(db, id_r)
    ]


@router.post("/runs/{id_r}/evaluations", status_code=201)
def enqueue_evaluation(id_r: int, payload: EvaluationCreate, db: Session = Depends(get_db)):
    """Encola un método sobre un run. La API no espera a que termine.

    Sólo se evalúan runs de modelo terminados: uno de preprocesamiento no
    tiene tópicos, y uno que sigue corriendo todavía no los guardó.

    Un método ya aplicado se rechaza (409), salvo que esté en ERROR o
    INTERRUPTED (reintento) o que venga `force` y esté FINISHED (recalcular).
    """
    run = crud.obtener_run(db, id_r)
    if run is None:
        raise HTTPException(status_code=404, detail=f"Run {id_r} no encontrado")
    if crud.get_evaluation_method(db, payload.id_em) is None:
        raise HTTPException(status_code=404, detail=f"Método de evaluación {payload.id_em} no encontrado")
    if run.id_mi is None or run.status_r != FINISHED:
        raise HTTPException(
            status_code=400,
            detail="Sólo se pueden evaluar runs de modelo en estado FINISHED",
        )
    try:
        crud.enqueue_evaluation(db, id_r, payload.id_em, force=payload.force)
        db.commit()
        return {"id_r": id_r, "id_em": payload.id_em, "mensaje": "Evaluación encolada correctamente"}
    except ValueError as e:
        db.rollback()
        raise HTTPException(status_code=409, detail=str(e))
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(e))
