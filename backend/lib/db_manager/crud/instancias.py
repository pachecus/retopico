"""Instancias de modelo (`model_instance`)."""

from sqlalchemy.orm import Session, joinedload

from ..models import ModelInstance, Run


# ============================================================
# MODEL INSTANCE
# ============================================================

# --- Lectura ---

def listar_model_instances(session: Session):
    """Todas las instancias de modelos, con su modelo base asociado y la lista de runs."""
    return (
        session.query(ModelInstance)
        .options(
            joinedload(ModelInstance.model_1),
            joinedload(ModelInstance.runs_n)
        )
        .order_by(ModelInstance.id_mi.desc())
        .all()
    )


def obtener_model_instance(session: Session, id_mi: int):
    """La instancia con ese id, o None."""
    return session.get(ModelInstance, id_mi)


def model_instances_por_nombre(session: Session, patron: str):
    """Las instancias cuyo nombre cumple el patrón de `LIKE` (`%` y `_` son comodines)."""
    return session.query(ModelInstance).filter(ModelInstance.name_mi.like(patron)).all()

# --- Creación ---

def crear_model_instance(
    session: Session,
    id_mdl: int,
    name_mi: str,
    params_mi: dict | None = None
):
    """Alta de una nueva instancia de modelo con sus hiperparámetros."""
    nuevo = ModelInstance(
        id_mdl=id_mdl,
        name_mi=name_mi,
        params_mi=params_mi,
    )
    session.add(nuevo)
    session.flush()
    return nuevo

# --- Modificación ---

def modificar_model_instance(
    session: Session,
    id_mi: int,
    name_mi: str | None = None,
    params_mi: dict | None = None
):
    """Actualiza el nombre y/o hiperparámetros de una instancia existente."""
    inst = session.query(ModelInstance).filter_by(id_mi=id_mi).first()
    if not inst:
        return None
        
    if name_mi is not None:
        inst.name_mi = name_mi
    if params_mi is not None:
        inst.params_mi = params_mi
        
    session.flush()
    return inst

# --- Borrado ---

def borrar_model_instance(session: Session, id_mi: int):
    """Elimina una instancia, siempre que no esté siendo usada en un Run."""
    inst = session.query(ModelInstance).filter_by(id_mi=id_mi).first()
    if not inst:
        return None
        
    en_uso = session.query(Run).filter(Run.id_mi == id_mi).count()
    if en_uso:
        raise ValueError(
            f"La instancia {id_mi} está en uso por {en_uso} run(s). "
            "Elimina las corridas primero."
        )
        
    session.delete(inst)
    session.flush()
    return inst
