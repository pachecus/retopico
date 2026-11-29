"""Redes sociales (`social_media`)."""

from sqlalchemy.orm import Session

from ..models import SocialMedia


# ============================================================
# SOCIAL MEDIA
# ============================================================

# --- Lectura ---

def listar_social_media(session: Session):
    """Todas las redes sociales, retiradas incluidas: sus mensajes siguen siendo
    corpus. Quien necesite sólo las activas filtra por `enabled_sm`, que viaja
    en la fila.
    """
    return session.query(SocialMedia).order_by(SocialMedia.id_sm).all()


def cambiar_estado_social_media(session: Session, id_sm: int, enabled_sm: bool):
    """Retira una red o la vuelve a poner en recolección. No hace commit.

    No toca los schedules: el filtro de `proximo_schedule` alcanza para que no
    corran, y pausarlos acá sería una escritura que al reactivar nadie deshace.
    """
    fila = session.get(SocialMedia, id_sm)
    if fila is None:
        raise LookupError(f"No existe la red social {id_sm}")
    fila.enabled_sm = enabled_sm
    session.flush()
    return fila
