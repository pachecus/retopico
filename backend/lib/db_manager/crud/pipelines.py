"""Pipelines de preprocesamiento y su secuencia de pasos."""

from sqlalchemy import func
from sqlalchemy.orm import Session

from ..models import PipelineSequence, Preprocessing, PreprocessingPipeline


# ============================================================
# PREPROCESSING PIPELINE
# ============================================================

# --- Lectura ---

def listar_pipelines(session: Session):
    return (
        session.query(
            PreprocessingPipeline.id_pp, PreprocessingPipeline.name_pp,
            PreprocessingPipeline.desc_pp,
            func.count(PipelineSequence.id_p).label("steps_count"),
        )
        .outerjoin(PipelineSequence, PipelineSequence.id_pp == PreprocessingPipeline.id_pp)
        .group_by(PreprocessingPipeline.id_pp)
        .order_by(PreprocessingPipeline.name_pp)
        .all()
    )


def listar_pipelines_combo(session: Session):
    """Pipelines de preprocesamiento, sin agregaciones — para un <select>.

    No es `listar_pipelines`: esa devuelve filas con `steps_count` para la
    tabla de administración, join que acá no hace falta ni conviene pagar.
    """
    return (
        session.query(PreprocessingPipeline)
        .order_by(PreprocessingPipeline.id_pp)
        .all()
    )


def obtener_pipeline_con_pasos(session: Session, id_pp: int):
    """Pipeline + sus pasos ordenados por order_ps, con el detalle del módulo (join a Preprocessing)."""
    pipeline = (
        session.query(PreprocessingPipeline)
        .filter(PreprocessingPipeline.id_pp == id_pp)
        .one_or_none()
    )
    if pipeline is None:
        return None
    pasos = (
        session.query(
            PipelineSequence.order_ps, Preprocessing.id_p, Preprocessing.name_p,
            Preprocessing.version_p, Preprocessing.params_p,
        )
        .join(Preprocessing, Preprocessing.id_p == PipelineSequence.id_p)
        .filter(PipelineSequence.id_pp == id_pp)
        .order_by(PipelineSequence.order_ps)
        .all()
    )
    return pipeline, pasos

# --- Creación ---

def crear_pipeline(session: Session, name_pp: str, desc_pp: str | None = None):
    """
    Crea un pipeline nuevo, sin pasos. Los pasos se agregan después con
    `reemplazar_secuencia_pipeline`.
    No hace commit: el llamador controla la transacción.
    """
    nuevo = PreprocessingPipeline(name_pp=name_pp, desc_pp=desc_pp)
    session.add(nuevo)
    session.flush()  # para que nuevo.id_pp quede disponible sin necesidad de commit
    return nuevo

# --- Modificación ---

def actualizar_pipeline(session: Session, id_pp: int, **campos):
    """
    Actualiza name_pp / desc_pp de un pipeline existente.
    Devuelve el objeto actualizado, o None si no existe.
    """
    pipeline = (
        session.query(PreprocessingPipeline)
        .filter(PreprocessingPipeline.id_pp == id_pp)
        .one_or_none()
    )
    if pipeline is None:
        return None
    campos_permitidos = {"name_pp", "desc_pp"}
    for campo, valor in campos.items():
        if campo in campos_permitidos:
            setattr(pipeline, campo, valor)
    session.flush()
    return pipeline


def reemplazar_secuencia_pipeline(session: Session, id_pp: int, secuencia: list[int]):
    """
    Reemplaza por completo la secuencia de pasos de un pipeline.

    `secuencia` es una lista ordenada de `id_p`; la posición en la lista
    define `order_ps` (empezando en 1). Cubre en una sola operación los casos
    de agregar, quitar y reordenar pasos: siempre se manda la lista final
    deseada.

    No permite módulos repetidos, porque la PK de `pipeline_sequence` es
    (id_p, id_pp): un mismo módulo no puede aparecer dos veces en el mismo
    pipeline. Tampoco permite `id_p` que no existan en el catálogo.

    Borra la secuencia anterior y crea la nueva dentro de la misma
    transacción (no hace commit acá), para no dejar el pipeline en un estado
    intermedio si algo falla a mitad de camino.

    Devuelve el pipeline, o None si no existe.
    """
    pipeline = (
        session.query(PreprocessingPipeline)
        .filter(PreprocessingPipeline.id_pp == id_pp)
        .one_or_none()
    )
    if pipeline is None:
        return None

    if len(secuencia) != len(set(secuencia)):
        raise ValueError("Un mismo módulo no puede aparecer más de una vez en el pipeline.")

    if secuencia:
        existentes = {
            id_p
            for (id_p,) in session.query(Preprocessing.id_p)
            .filter(Preprocessing.id_p.in_(secuencia))
            .all()
        }
        faltantes = set(secuencia) - existentes
        if faltantes:
            raise ValueError(f"Módulo(s) inexistente(s): {sorted(faltantes)}")

    session.query(PipelineSequence).filter(PipelineSequence.id_pp == id_pp).delete()
    session.flush()
    for orden, id_p in enumerate(secuencia, start=1):
        session.add(PipelineSequence(id_p=id_p, id_pp=id_pp, order_ps=orden))
    session.flush()
    return pipeline

# --- Borrado ---

def eliminar_pipeline(session: Session, id_pp: int):
    """
    Borra un pipeline junto con su secuencia de pasos. Lanza ValueError si el
    pipeline ya tiene mensajes procesados (`message_versions`) o runs
    asociados, para no perder trazabilidad de resultados ya generados.
    Devuelve el objeto borrado, o None si no existía.
    """
    pipeline = (
        session.query(PreprocessingPipeline)
        .filter(PreprocessingPipeline.id_pp == id_pp)
        .one_or_none()
    )
    if pipeline is None:
        return None
    if pipeline.messages_clean_n or pipeline.run_n:
        raise ValueError(
            f"El pipeline {id_pp} ya tiene mensajes procesados o runs asociados; no se puede borrar."
        )
    session.query(PipelineSequence).filter(PipelineSequence.id_pp == id_pp).delete()
    session.delete(pipeline)
    session.flush()
    return pipeline
