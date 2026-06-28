"""
Funciones de acceso a datos (capa "CRUD").

Estas son las funciones que, más adelante, los endpoints de Flask van
a llamar. Por ahora se pueden probar directo desde una consola Python
o un script, sin necesidad de tener el servidor HTTP corriendo.

Convención: cada función recibe una `session` ya abierta (no la crea
ni la cierra ella misma) para que quien la llama controle el ciclo de
vida de la transacción (commit/rollback) según el caso de uso.
"""

from sqlalchemy import func
from sqlalchemy.orm import Session

from models import SocialMedia, Forum, Thread, Message, MessageClean, DynamicTopic


# ============================================================
# LECTURA
# ============================================================

def listar_social_media(session: Session):
    """Todas las redes sociales registradas."""
    return session.query(SocialMedia).order_by(SocialMedia.id_sm).all()


def contar_registros(session: Session):
    """Resumen general: total de filas por tabla clave. Para op_resumen()."""
    return {
        "forum": session.query(func.count(Forum.id_f)).scalar(),
        "thread": session.query(func.count(Thread.id_t)).scalar(),
        "messages": session.query(func.count(Message.id_m)).scalar(),
        "dynamic_topics": session.query(func.count(DynamicTopic.id_dt)).scalar(),
    }


# ============================================================
# ESCRITURA
# ============================================================
