"""Los tópicos de un run, para evaluarlo y para mostrarlo."""

from datetime import date, datetime, time, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..models import (
    DynamicTopic, Forum, Message, MessageTopic, MessageVersion, Run, SocialMedia,
    Thread,
)


# ============================================================
# EVALUATION
# ============================================================

# Dos grupos: lo que `lib/evaluation` necesita leer de un run (tópicos,
# asignaciones, conteos por fuente) y la cola de `evaluation`, que el
# orquestador de procesamiento consume igual que la de `run`.

# --- Lectura: datos de un run para evaluar ---

def topics_of_run(session: Session, id_r: int):
    """Tópicos de un run, `(id_dt, name_dt, keywords_dt, is_outlier_dt)` en el
    orden en que se guardaron (el del modelo)."""
    return (
        session.query(DynamicTopic.id_dt, DynamicTopic.name_dt,
                      DynamicTopic.keywords_dt, DynamicTopic.is_outlier_dt)
        .filter(DynamicTopic.id_r == id_r)
        .order_by(DynamicTopic.id_dt)
        .all()
    )


def topic_assignments(session: Session, id_r: int) -> dict[int, int]:
    """`{id_m: id_dt}` de un run. `message_dt` guarda sólo el tópico
    dominante, así que es una entrada por mensaje."""
    rows = (
        session.query(MessageTopic.id_m, MessageTopic.id_dt)
        .join(DynamicTopic, DynamicTopic.id_dt == MessageTopic.id_dt)
        .filter(DynamicTopic.id_r == id_r)
        .all()
    )
    return {r.id_m: r.id_dt for r in rows}


def contar_asignaciones(session: Session, id_r: int) -> int:
    """Cuántas entradas de `message_dt` tiene un run: lo mismo que `len` de
    `topic_assignments`, sin traerlas."""
    return (
        session.query(func.count())
        .select_from(MessageTopic)
        .join(DynamicTopic, DynamicTopic.id_dt == MessageTopic.id_dt)
        .filter(DynamicTopic.id_r == id_r)
        .scalar()
    )


def _message_counts_by_thread_and_topic(id_r: int):
    """Subquery `(id_t, id_dt, cnt)`: los mensajes del run agrupados por hilo
    y tópico ANTES de tocar thread/forum.

    Mismo criterio que `_conteo_mensajes_por_thread`, con el tópico como
    dimensión extra. El filtro por run entra por `dynamic_topics` (unas
    decenas de filas) y de ahí a `message_dt` por el índice de `id_dt`, que
    ya incluye `id_m`. El salto a `messages` es inevitable —es la única que
    sabe el hilo de cada mensaje— pero es por PK. Lo que sale tiene una fila
    por (hilo, tópico): miles, no el total de mensajes.
    """
    return (
        select(
            Message.id_t,
            MessageTopic.id_dt,
            func.count(MessageTopic.id_m).label("cnt"),
        )
        .select_from(MessageTopic)
        .join(DynamicTopic, DynamicTopic.id_dt == MessageTopic.id_dt)
        .join(Message, Message.id_m == MessageTopic.id_m)
        .where(DynamicTopic.id_r == id_r)
        .group_by(Message.id_t, MessageTopic.id_dt)
        .subquery()
    )


def topic_counts_by_source(session: Session, id_r: int) -> list[dict]:
    """Mensajes por (red, foro, tópico) de un run: el insumo del Sankey.

    Una fila por combinación con al menos un mensaje. Cuenta con COUNT y no
    sumando probabilidades porque `message_dt` guarda sólo el dominante: un
    mensaje, una fila. Los niveles red→tópico y foro→tópico son sumas sobre
    estas mismas filas.
    """
    conteo_sq = _message_counts_by_thread_and_topic(id_r)
    rows = (
        session.query(
            SocialMedia.id_sm,
            SocialMedia.name_sm.label("source"),
            Forum.id_f,
            Forum.name_f.label("forum"),
            conteo_sq.c.id_dt,
            func.sum(conteo_sq.c.cnt).label("messages"),
        )
        .select_from(conteo_sq)
        .join(Thread, Thread.id_t == conteo_sq.c.id_t)
        .join(Forum, Forum.id_f == Thread.id_f)
        .join(SocialMedia, SocialMedia.id_sm == Forum.id_sm)
        .group_by(
            SocialMedia.id_sm, SocialMedia.name_sm,
            Forum.id_f, Forum.name_f, conteo_sq.c.id_dt,
        )
        .all()
    )
    # SUM devuelve Decimal en MariaDB: se pasa a int para que sea serializable.
    return [{**r._asdict(), "messages": int(r.messages)} for r in rows]


def topic_counts_by_day(session: Session, id_r: int) -> list[dict]:
    """Mensajes por (tópico, día) de un run: el insumo de la pestaña «En el
    tiempo» de Tópicos.

    Una fila por combinación con al menos un mensaje, `{"id_dt", "dia",
    "messages"}`, con `dia` en ISO. El día es el de `date_m`, en la hora que
    guarda la base. Como en `topic_counts_by_source`, cuenta filas de
    `message_dt`, que guarda sólo el tópico dominante de cada mensaje. Agrupar
    por semana o por mes queda para quien lo usa: con días alcanza para todo y
    un run de varios años son unos miles de filas por tópico, no millones.
    """
    dia = func.date(Message.date_m).label("dia")
    rows = (
        session.query(MessageTopic.id_dt, dia, func.count().label("messages"))
        .select_from(DynamicTopic)
        .join(MessageTopic, MessageTopic.id_dt == DynamicTopic.id_dt)
        .join(Message, Message.id_m == MessageTopic.id_m)
        .filter(DynamicTopic.id_r == id_r)
        .group_by(MessageTopic.id_dt, dia)
        .all()
    )
    return [{"id_dt": r.id_dt, "dia": r.dia.isoformat() if hasattr(r.dia, "isoformat") else str(r.dia),
             "messages": int(r.messages)} for r in rows]


def topic_messages(session: Session, id_r: int, id_dt: int, n: int,
                   orden: str = "probabilidad", desde: date | None = None,
                   hasta: date | None = None) -> dict:
    """Los mensajes crudos de un tópico de un run, con su texto preprocesado.

    `orden`: "probabilidad" da los más típicos del tópico (el score más alto
    de `message_dt`), "azar" una muestra sin sesgo y "recientes" los últimos.
    Los más típicos solos engañan: muestran el centro del tópico y esconden
    lo que tiene adentro de verdad, por eso está la muestra al azar.

    `desde` y `hasta` (los dos días incluidos, en la hora que guarda la base)
    dejan sólo los mensajes de ese rango, y `total` cuenta los del rango: es lo
    que usa la pestaña «En el tiempo» para ver un tópico en un día, una semana o
    un mes.

    El texto limpio es el del pipeline del run (`message_versions`), el que
    vio el modelo; puede faltar si se borró. Devuelve None si el tópico no es
    del run.
    """
    topico = (
        session.query(DynamicTopic.id_dt, Run.id_pp)
        .join(Run, Run.id_r == DynamicTopic.id_r)
        .filter(DynamicTopic.id_dt == id_dt, DynamicTopic.id_r == id_r)
        .one_or_none()
    )
    if topico is None:
        return None
    filtros = [MessageTopic.id_dt == id_dt]
    if desde is not None:
        filtros.append(Message.date_m >= datetime.combine(desde, time.min))
    if hasta is not None:
        # Menor que el día siguiente: entra el último día entero.
        filtros.append(Message.date_m < datetime.combine(hasta + timedelta(days=1), time.min))
    total_q = session.query(func.count(MessageTopic.id_m))
    if desde is not None or hasta is not None:
        total_q = total_q.join(Message, Message.id_m == MessageTopic.id_m)
    total = total_q.filter(*filtros).scalar()
    orden_sql = {
        "probabilidad": (MessageTopic.probability_mdt.desc(), MessageTopic.id_m),
        "azar": (func.rand(),),
        "recientes": (Message.date_m.desc(),),
    }[orden]
    rows = (
        session.query(
            Message.id_m,
            Message.date_m.label("fecha"),
            Message.message_m.label("mensaje"),
            MessageVersion.clean_message_mv.label("mensaje_limpio"),
            MessageTopic.probability_mdt.label("probabilidad"),
            SocialMedia.name_sm.label("red_social"),
            Forum.name_f.label("foro"),
            Thread.name_t.label("hilo"),
        )
        .select_from(MessageTopic)
        .join(Message, Message.id_m == MessageTopic.id_m)
        .join(Thread, Thread.id_t == Message.id_t)
        .join(Forum, Forum.id_f == Thread.id_f)
        .join(SocialMedia, SocialMedia.id_sm == Forum.id_sm)
        .outerjoin(MessageVersion, (MessageVersion.id_m == Message.id_m)
                   & (MessageVersion.id_pp == topico.id_pp))
        .filter(*filtros)
        .order_by(*orden_sql)
        .limit(n)
        .all()
    )
    return {"total": int(total or 0), "mensajes": [r._asdict() for r in rows]}
