"""Resúmenes que cruzan varias tablas."""

from sqlalchemy import func
from sqlalchemy.orm import Session

from ..models import DynamicTopic, Forum, Message, MessageVersion, Thread
from .mensajes_escritura import contar_mensajes_sin_idioma


# ============================================================
# GENERAL — resúmenes que cruzan varias tablas
# ============================================================

def contar_registros(session: Session):
    """Resumen general: total de filas por tabla clave. Para op_resumen()."""
    return {
        "forum": session.query(func.count(Forum.id_f)).scalar(),
        "thread": session.query(func.count(Thread.id_t)).scalar(),
        "messages": session.query(func.count(Message.id_m)).scalar(),
        "dynamic_topics": session.query(func.count(DynamicTopic.id_dt)).scalar(),
        # Sale del índice `ix_messages_language_m`, no recorre la tabla.
        "messages_without_language": contar_mensajes_sin_idioma(session),
    }


def diagnostico(session: Session) -> dict:
    """Foto del estado de la base, para mirar después de una parada.

    Foto y no veredicto: de cuatro chequeos que probamos contra datos reales,
    tres daban falsas alarmas. Queda uno solo, y el resto son números para
    comparar contra el reporte anterior. Tarda cerca de un minuto.
    """
    foros_sin_threads = (
        session.query(func.count(Forum.id_f))
        .filter(~Forum.thread_n.any())
        .scalar()
    )

    ultimo_por_foro = (
        session.query(Forum.name_f, func.max(Message.date_m))
        .join(Thread, Thread.id_f == Forum.id_f)
        .join(Message, Message.id_t == Thread.id_t)
        .group_by(Forum.id_f, Forum.name_f)
        .all()
    )

    return {
        "conteos": {
            "mensajes": session.query(func.count(Message.id_m)).scalar(),
            "threads": session.query(func.count(Thread.id_t)).scalar(),
            "foros": session.query(func.count(Forum.id_f)).scalar(),
            "message_versions": session.query(func.count(MessageVersion.id_m)).scalar(),
        },
        "ultimo_mensaje_por_foro": {
            nombre: fecha.isoformat() if fecha else None
            for nombre, fecha in ultimo_por_foro
        },
        "chequeos": {
            "foros_sin_threads": {
                "estado": "OK" if foros_sin_threads == 0 else "FALLA",
                "valor": foros_sin_threads,
            },
        },
    }
