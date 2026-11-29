"""Modelos de tópicos (`model`)."""

from sqlalchemy.orm import Session

from ..models import Model, ModelInstance


# ============================================================
# MODEL
# ============================================================

# --- Lectura ---

def listar_modelos(session: Session):
    """Modelos de tópicos disponibles."""
    return session.query(Model).order_by(Model.id_mdl).all()


def obtener_modelo(session: Session, id_mdl: int):
    """El modelo con ese id, o None."""
    return session.get(Model, id_mdl)

# --- Creación ---

def crear_modelo(
    session: Session,
    name_mdl: str,
    desc_mdl: str | None,
    params_mdl: dict,
    trainable_mdl: bool = True
):
    """Alta de un nuevo modelo base (algoritmo)."""
    nuevo = Model(
        name_mdl=name_mdl,
        desc_mdl=desc_mdl,
        params_mdl=params_mdl,
        trainable_mdl=trainable_mdl
    )
    session.add(nuevo)
    session.flush()
    return nuevo

# --- Modificación ---

def actualizar_modelo(session: Session, id_mdl: int, **campos):
    """
    Actualiza los campos indicados de un modelo base.
    Devuelve el objeto actualizado, o None si no existe.
    """
    modelo = session.query(Model).filter(Model.id_mdl == id_mdl).one_or_none()
    if modelo is None:
        return None
    campos_permitidos = {"name_mdl", "desc_mdl", "params_mdl", "trainable_mdl"}
    for campo, valor in campos.items():
        if campo in campos_permitidos:
            setattr(modelo, campo, valor)
    session.flush()
    return modelo

# --- Borrado ---

def eliminar_modelo(session: Session, id_mdl: int):
    """
    Borra un modelo base del catálogo. Lanza ValueError si el modelo está en uso
    por alguna instancia.
    Devuelve el objeto borrado, o None si no existía.
    """
    modelo = session.query(Model).filter(Model.id_mdl == id_mdl).one_or_none()
    if modelo is None:
        return None
        
    en_uso = session.query(ModelInstance).filter(ModelInstance.id_mdl == id_mdl).count()
    if en_uso:
        raise ValueError(
            f"El modelo {id_mdl} está en uso por {en_uso} instancia(s); "
            "elimina las instancias primero."
        )
        
    session.delete(modelo)
    session.flush()
    return modelo
