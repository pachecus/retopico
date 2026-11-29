"""Runs: la cola de tareas y su ciclo de vida."""

from datetime import datetime

from sqlalchemy import func
from sqlalchemy.orm import Session, joinedload

from ..models import Run
from .usuarios import get_or_create_user, local_user_name
from .evaluaciones import enqueue_run_evaluations
from ...dominio import params_run
from ...dominio.estados import ERROR, FINISHED, INTERRUPTED, READY, RUNNING


# ============================================================
# RUN
# ============================================================

# --- Lectura ---

def _run_con_nombres(session: Session):
    """Runs con sus relaciones cargadas: la vista muestra nombres, y sin
    `joinedload` cada fila dispararía cuatro consultas más."""
    return session.query(Run).options(
        joinedload(Run.preprocessing_pipeline_1),
        # model_instance_1 → model_1 para llegar al nombre del modelo base
        joinedload(Run.model_instance_1),
        joinedload(Run.snapshot_1),
        joinedload(Run.user_1),
    )


def listar_runs(session: Session):
    """Todas las corridas, de la más nueva a la más vieja."""
    return _run_con_nombres(session).order_by(Run.id_r.desc()).all()


def obtener_run(session: Session, id_r: int):
    """Una corrida por su PK. Devuelve None si no existe."""
    return _run_con_nombres(session).filter(Run.id_r == id_r).one_or_none()


def es_run_de_cluster(run: Run) -> bool:
    """Si el run se ejecuta en el cluster y no en el orquestador local: lo marca
    `crear_run(..., for_cluster=True)` con `params_r["cluster"]`."""
    return params_run.es_de_cluster(params_run.params_de(run))


def proximo_run(session: Session):
    """El primero de la cola, o None. Sin reloj ni franja: un run es de un
    solo uso y se atiende por orden de llegada."""
    return (
        session.query(Run)
        .filter(Run.status_r == READY)
        .order_by(Run.id_r)
        .first()
    )

# --- Creación ---

def crear_run(
    session: Session,
    id_pp: int,
    id_mi: int | None = None,
    id_ss: int | None = None,
    id_u: int | None = None,
    desc_r: str | None = None,
    params_r: dict | None = None,
    is_training_r: bool = False,
    for_cluster: bool = False,
):
    """Encola una corrida. No hace commit.

    `date_r` no se toca: la sella el orquestador al empezar. `status_r` queda
    en el default 'READY', que es lo que hace que el orquestador la levante,
    salvo con `for_cluster`: ahí nace directo en 'INTERRUPTED' —en el mismo
    INSERT, sin pasar por READY, así el orquestador no le puede ganar— y
    `params_r` lleva `"cluster": true` para que la vista la distinga de una
    que se cortó. La cierra el import del resultado (`POST /runs/{id}/importar`).

    Sin `id_u`, el run queda a nombre del `USUARIO` del .env. Si tampoco está
    configurado, queda sin autor.
    """
    if id_u is None and (name_u := local_user_name()):
        id_u = get_or_create_user(session, name_u).id_u
    if for_cluster:
        params_r = {**(params_r or {}), params_run.CLUSTER: True}
    nuevo = Run(
        id_pp=id_pp,
        id_mi=id_mi,
        id_ss=id_ss,
        id_u=id_u,
        desc_r=desc_r,
        params_r=params_r,
        is_training_r=is_training_r,
    )
    if for_cluster:
        nuevo.status_r = INTERRUPTED
    session.add(nuevo)
    session.flush()  # id_r queda disponible sin commit
    return nuevo

# --- Modificación ---

def recuperar_runs_colgados(session: Session) -> int:
    """RUNNING -> INTERRUPTED. Mismo criterio que en schedules."""
    return (
        session.query(Run)
        .filter(Run.status_r == RUNNING)
        .update({Run.status_r: INTERRUPTED}, synchronize_session=False)
    )


def iniciar_run(session: Session, id_r: int) -> None:
    """Toma el run. `date_r` es cuándo se ejecutó, no cuándo se encoló."""
    (
        session.query(Run)
        .filter(Run.id_r == id_r)
        .update({Run.status_r: RUNNING, Run.date_r: func.now()},
                synchronize_session=False)
    )


def registrar_ejecucion_cluster(session: Session, id_r: int, fecha: datetime | None = None) -> None:
    """El `date_r` de una corrida del cluster, al importar su resultado: `fecha`
    (cuándo arrancó allá) o la hora actual. No pisa una fecha que ya tenga."""
    (
        session.query(Run)
        .filter(Run.id_r == id_r, Run.date_r.is_(None))
        .update({Run.date_r: fecha or func.now()}, synchronize_session=False)
    )


def reintentar_run(session: Session, id_r: int) -> Run | None:
    """Reencola un run que terminó en ERROR: lo manda de vuelta a READY para
    que el orquestador lo levante en su próximo ciclo.

    Sólo se puede reintentar un run en ERROR. Si está en otro estado (por
    ejemplo RUNNING o READY) se rechaza: no tiene sentido resucitar algo que
    ya está corriendo o que ya está en cola.
    """
    run = session.query(Run).filter(Run.id_r == id_r).one_or_none()
    if run is None:
        return None
    if run.status_r not in (ERROR, INTERRUPTED):
        raise ValueError(
            f"El run {id_r} está en estado '{run.status_r}'; sólo se puede "
            "reintentar uno en ERROR o INTERRUPTED"
        )
    run.status_r = READY
    session.flush()
    return run


def interrupt_run(session: Session, id_r: int) -> bool:
    """READY -> INTERRUPTED, para sacar un run de la cola sin borrarlo. Vuelve
    con `reintentar_run`.

    El UPDATE lleva el estado en el WHERE y no se lee antes: entre leer y
    escribir el orquestador puede tomarlo, y lo que está en RUNNING no se
    frena desde acá. Devuelve False si no estaba en READY (o no existe).
    """
    return bool(
        session.query(Run)
        .filter(Run.id_r == id_r, Run.status_r == READY)
        .update({Run.status_r: INTERRUPTED}, synchronize_session=False)
    )


def delete_run(session: Session, id_r: int) -> None:
    """Borra un run en INTERRUPTED o ERROR. No hace commit.

    Sólo esos dos estados: READY se interrumpe primero, RUNNING lo tiene el
    orquestador y FINISHED es un resultado. Se rechaza también si tiene
    tópicos o evaluaciones: esos datos son el resultado de una corrida, no se
    tiran de rebote.

    Las `message_versions` no se tocan: cuelgan del pipeline (`id_pp`), no
    del run, y las reusa cualquier otro run con ese pipeline.

    LookupError si no existe, ValueError si no se puede borrar.
    """
    run = session.get(Run, id_r)
    if run is None:
        raise LookupError(f"Run {id_r} no encontrado")
    if run.status_r not in (INTERRUPTED, ERROR):
        raise ValueError(
            f"El run {id_r} está en '{run.status_r}'; sólo se borra uno en "
            "INTERRUPTED o ERROR"
        )
    if run.dynamic_topics_n or run.evaluation_n:
        raise ValueError(
            f"El run {id_r} tiene tópicos o evaluaciones guardados; no se borra"
        )
    session.delete(run)
    session.flush()


def cerrar_run(session: Session, id_r: int, estado: str) -> None:
    """Cierra el run con su resultado.

    Al cerrar en FINISHED encola además sus evaluaciones (ver
    `enqueue_run_evaluations`). Va acá y no en cada llamador porque a
    FINISHED se llega por dos caminos —el orquestador y el import del
    cluster— y los dos tienen que disparar lo mismo.
    """
    (
        session.query(Run)
        .filter(Run.id_r == id_r)
        .update({Run.status_r: estado}, synchronize_session=False)
    )
    if estado == FINISHED:
        enqueue_run_evaluations(session, id_r)
