"""Snapshots: cortes reproducibles del corpus."""

from sqlalchemy import func
from sqlalchemy.orm import Session

from ..models import Message, Snapshot


# ============================================================
# SNAPSHOT
# ============================================================

# --- Lectura ---

def listar_snapshots(session: Session):
    """Todos los snapshots, del más reciente al más viejo."""
    return session.query(Snapshot).order_by(Snapshot.id_ss.desc()).all()

# --- Creación ---

def crear_snapshot(session: Session, name_ss: str, desc_ss: str | None = None):
    """Fija un corte del corpus: los mensajes hasta el `id_m` más alto de ahora.

    El corte es por orden de inserción, no por fecha del mensaje. `msg_qtty_ss` no
    se recalcula: lo baja `borrar_mensajes` cuando borra por debajo del corte, y
    un borrado por otro camino lo deja mintiendo. El COUNT tarda unos segundos.
    No hace commit.
    """
    max_id_m = session.query(func.max(Message.id_m)).scalar()
    if max_id_m is None:
        raise ValueError("No se puede crear un snapshot sobre un corpus vacío")

    cantidad = (
        session.query(func.count(Message.id_m))
        .filter(Message.id_m <= max_id_m)
        .scalar()
    )

    nuevo = Snapshot(
        name_ss=name_ss,
        desc_ss=desc_ss,
        max_id_m_ss=max_id_m,
        msg_qtty_ss=cantidad,
        date_ss=func.now(),  # el reloj de la base, no el del contenedor
    )
    session.add(nuevo)
    session.flush()  # id_ss queda disponible sin commit
    return nuevo
