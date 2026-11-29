"""Usuarios (`user`)."""

import os

from sqlalchemy.orm import Session

from ..models import User


# ============================================================
# USER
# ============================================================

# Cada base es de una persona: su nombre sale del `USUARIO` del .env y la fila
# de `user` se crea sola la primera vez que hace falta. No hay alta manual.

# --- Lectura ---

def local_user_name() -> str | None:
    """El `USUARIO` del .env, o None si no está configurado."""
    return (os.getenv("USUARIO") or "").strip() or None

# --- Creación ---

def get_or_create_user(session: Session, name_u: str) -> User:
    """El usuario con ese nombre; lo crea si no existe. No hace commit.

    La comparación es la de la base (`utf8mb4_uca1400_ai_ci`): no distingue
    mayúsculas ni tildes, igual que la restricción única de `name_u`.
    """
    name_u = name_u.strip()
    if not name_u or len(name_u) > User.name_u.type.length:
        raise ValueError(
            f"Nombre de usuario inválido: tiene que tener entre 1 y "
            f"{User.name_u.type.length} caracteres"
        )
    user = session.query(User).filter(User.name_u == name_u).first()
    if user is None:
        user = User(name_u=name_u)
        session.add(user)
        session.flush()  # id_u queda disponible sin commit
    return user
