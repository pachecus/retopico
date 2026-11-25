"""Evaluaciones: el catálogo de métodos y la cola."""

import json

from sqlalchemy import Text, func
from sqlalchemy.orm import Session, joinedload

from ..models import DynamicTopic, Evaluation, EvaluationMethod
from ...dominio.estados import ERROR, FINISHED, INTERRUPTED, READY, RUNNING


# --- Lectura: catálogo y cola ---

def list_evaluation_methods(session: Session):
    """Catálogo de métodos, por id."""
    return session.query(EvaluationMethod).order_by(EvaluationMethod.id_em).all()


def get_evaluation_method(session: Session, id_em: int):
    """Un método por su PK. Devuelve None si no existe."""
    return session.get(EvaluationMethod, id_em)


def list_evaluations(session: Session, id_r: int):
    """Las evaluaciones de un run, con su método cargado."""
    return (
        session.query(Evaluation)
        .options(joinedload(Evaluation.evaluation_method_1))
        .filter(Evaluation.id_r == id_r)
        .order_by(Evaluation.id_em)
        .all()
    )


def list_all_evaluations(session: Session):
    """Todas las evaluaciones de todos los runs, con su método cargado. Para
    las vistas de conjunto (el dashboard): cuántas hay pendientes o en error
    y la comparación de métricas entre runs."""
    return (
        session.query(Evaluation)
        .options(joinedload(Evaluation.evaluation_method_1))
        .order_by(Evaluation.id_r, Evaluation.id_em)
        .all()
    )


def list_all_evaluations_global(session: Session) -> list[dict]:
    """Lo mismo que `list_all_evaluations`, pero de cada resultado sólo trae
    `global` y `error`: `{id_r, id_em, name_em, status_ev, global, error}`, en el
    mismo orden.

    Los recorta la base (`JSON_EXTRACT`) y no Python: el resultado entero de
    `source_flow` guarda conteos por tópico y por foro, y traer y leer todos
    (19 MB con 2.086 evaluaciones, en noviembre de 2026) era casi todo el costo
    de la vista de conjunto, que los descarta. Lo que no está en el resultado, o
    un resultado NULL, queda en None, igual que con `.get`.
    """
    def parte(ruta):
        return func.json_extract(Evaluation.results_ev, ruta, type_=Text)

    filas = (
        session.query(
            Evaluation.id_r, Evaluation.id_em, EvaluationMethod.name_em, Evaluation.status_ev,
            parte("$.global").label("global_"), parte("$.error").label("error"),
        )
        .outerjoin(EvaluationMethod, EvaluationMethod.id_em == Evaluation.id_em)
        .order_by(Evaluation.id_r, Evaluation.id_em)
        .all()
    )
    return [
        {
            "id_r": f.id_r, "id_em": f.id_em, "name_em": f.name_em, "status_ev": f.status_ev,
            "global": json.loads(f.global_) if f.global_ is not None else None,
            "error": json.loads(f.error) if f.error is not None else None,
        }
        for f in filas
    ]


def next_evaluation(session: Session):
    """La primera evaluación en READY, o None.

    Orden por (id_r, id_em) y no por llegada: la tabla no guarda cuándo se
    encoló. Con evaluaciones que tardan segundos no cambia nada en la
    práctica.
    """
    return (
        session.query(Evaluation)
        .options(joinedload(Evaluation.evaluation_method_1))
        .filter(Evaluation.status_ev == READY)
        .order_by(Evaluation.id_r, Evaluation.id_em)
        .first()
    )

# --- Creación ---

def enqueue_evaluation(session: Session, id_r: int, id_em: int,
                       force: bool = False) -> Evaluation:
    """Encola un método sobre un run. No hace commit.

    La PK `(id_r, id_em)` hace que cada método se aplique una sola vez por
    run. Si ya hay una evaluación en ERROR o INTERRUPTED, se vuelve a READY
    (es un reintento) y se borra el resultado del intento anterior. En
    cualquier otro estado se rechaza con ValueError.

    Con `force` también se vuelve a READY una FINISHED, para recalcularla
    cuando cambió el método: su resultado anterior se pierde. Una READY o
    RUNNING se rechaza igual, porque ya está en curso.

    Que el run exista y sea de modelo lo valida quien llama.
    """
    existing = session.get(Evaluation, (id_r, id_em))
    if existing is None:
        nueva = Evaluation(id_r=id_r, id_em=id_em, status_ev=READY)
        session.add(nueva)
        session.flush()
        return nueva
    retryable = (ERROR, INTERRUPTED, FINISHED) if force else (ERROR, INTERRUPTED)
    if existing.status_ev not in retryable:
        raise ValueError(
            f"El método ya está aplicado a este run (estado '{existing.status_ev}'); "
            "sólo se puede reintentar uno en ERROR o INTERRUPTED, o recalcular uno FINISHED"
        )
    existing.status_ev = READY
    existing.results_ev = None
    session.flush()
    return existing

def enqueue_run_evaluations(session: Session, id_r: int) -> int:
    """Encola todos los métodos del catálogo sobre un run. No hace commit.

    Sólo si el run tiene tópicos guardados: sin tópicos no hay nada que
    evaluar (un run de preprocesamiento, o uno de modelo que no encontró
    corpus) y la evaluación terminaría en ERROR. Por eso el criterio es
    "tiene tópicos" y no "tiene modelo": el día que el import del cluster
    traiga resultados de modelo, esto le aplica sin cambiar nada.

    Los métodos que ya tienen una evaluación para este run se saltean, en
    cualquier estado: esto no reintenta, sólo completa lo que falta.
    Devuelve cuántas encoló.
    """
    has_topics = (
        session.query(DynamicTopic.id_dt).filter(DynamicTopic.id_r == id_r).first()
        is not None
    )
    if not has_topics:
        return 0

    existing = {ev.id_em for ev in session.query(Evaluation).filter(Evaluation.id_r == id_r)}
    enqueued = 0
    for method in list_evaluation_methods(session):
        if method.id_em not in existing:
            enqueue_evaluation(session, id_r, method.id_em)
            enqueued += 1
    return enqueued

# --- Modificación ---

def recover_hung_evaluations(session: Session) -> int:
    """RUNNING -> INTERRUPTED. Mismo criterio que `recuperar_runs_colgados`."""
    return (
        session.query(Evaluation)
        .filter(Evaluation.status_ev == RUNNING)
        .update({Evaluation.status_ev: INTERRUPTED}, synchronize_session=False)
    )


def start_evaluation(session: Session, id_r: int, id_em: int) -> None:
    """Toma la evaluación: RUNNING también funciona como lock."""
    (
        session.query(Evaluation)
        .filter(Evaluation.id_r == id_r, Evaluation.id_em == id_em)
        .update({Evaluation.status_ev: RUNNING}, synchronize_session=False)
    )


def close_evaluation(session: Session, id_r: int, id_em: int,
                     status: str, results: dict | None) -> None:
    """Cierra la evaluación con su estado y su resultado (o el error)."""
    (
        session.query(Evaluation)
        .filter(Evaluation.id_r == id_r, Evaluation.id_em == id_em)
        .update({Evaluation.status_ev: status, Evaluation.results_ev: results},
                synchronize_session=False)
    )
