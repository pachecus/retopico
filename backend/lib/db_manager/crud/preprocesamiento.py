"""Módulos de preprocesamiento (`preprocessing`)."""

from sqlalchemy import func
from sqlalchemy.orm import Session

from ..models import PipelineSequence, Preprocessing


# ============================================================
# PREPROCESSING — módulo de preprocesamiento
# ============================================================

# --- Lectura ---

def listar_modulos_preprocesamiento(session: Session):
    """Módulos + cantidad de pipelines donde aparecen, para la columna 'usado en N pipelines'."""
    return (
        session.query(
            Preprocessing.id_p, Preprocessing.name_p, Preprocessing.version_p,
            Preprocessing.desc_p, Preprocessing.date_p,
            func.count(PipelineSequence.id_pp).label("pipelines_count"),
        )
        .outerjoin(PipelineSequence, PipelineSequence.id_p == Preprocessing.id_p)
        .group_by(Preprocessing.id_p)
        .order_by(Preprocessing.name_p)
        .all()
    )


def obtener_modulo_preprocesamiento(session: Session, id_p: int):
    return session.query(Preprocessing).filter(Preprocessing.id_p == id_p).one_or_none()

# --- Creación ---

def crear_modulo_preprocesamiento(
    session: Session,
    name_p: str,
    version_p: str,
    desc_p: str | None = None,
    params_p: dict | None = None,
    date_p=None,
):
    """Da de alta un módulo nuevo en el catálogo de preprocesamiento.
    No hace commit: el llamador controla la transacción."""
    nuevo = Preprocessing(
        name_p=name_p,
        version_p=version_p,
        desc_p=desc_p,
        params_p=params_p,
        date_p=date_p,
    )
    session.add(nuevo)
    session.flush()  # para que nuevo.id_p quede disponible sin necesidad de commit
    return nuevo

# --- Modificación ---

def actualizar_modulo_preprocesamiento(session: Session, id_p: int, **campos):
    """
    Actualiza los campos indicados de un módulo existente.
    Campos modificables: name_p, desc_p, version_p, params_p.
    `date_p` no se toca acá a propósito: es fijo, registra cuándo se definió
    el paso y no debería cambiar al editarlo.
    Devuelve el objeto actualizado, o None si no existe.
    """
    modulo = session.query(Preprocessing).filter(Preprocessing.id_p == id_p).one_or_none()
    if modulo is None:
        return None
    campos_permitidos = {"name_p", "desc_p", "version_p", "params_p"}
    for campo, valor in campos.items():
        if campo in campos_permitidos:
            setattr(modulo, campo, valor)
    session.flush()
    return modulo

# --- Borrado ---

def eliminar_modulo_preprocesamiento(session: Session, id_p: int):
    """
    Borra un módulo del catálogo. Lanza ValueError si el módulo está en uso
    en algún pipeline (hay que sacarlo de la secuencia antes de borrarlo, para
    no dejar pipelines con pasos huérfanos).
    Devuelve el objeto borrado, o None si no existía.
    """
    modulo = session.query(Preprocessing).filter(Preprocessing.id_p == id_p).one_or_none()
    if modulo is None:
        return None
    en_uso = session.query(PipelineSequence).filter(PipelineSequence.id_p == id_p).count()
    if en_uso:
        raise ValueError(
            f"El módulo {id_p} está en uso en {en_uso} pipeline(s); sacalo de ahí antes de borrarlo."
        )
    session.delete(modulo)
    session.flush()
    return modulo
