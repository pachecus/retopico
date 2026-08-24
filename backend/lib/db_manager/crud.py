"""
Funciones de acceso a datos (capa "CRUD").

Estas son las funciones que, más adelante, los endpoints de la API van
a llamar. Por ahora se pueden probar directo desde una consola Python
o un script, sin necesidad de tener el servidor HTTP corriendo.

Convención: cada función recibe una `session` ya abierta (no la crea
ni la cierra ella misma) para que quien la llama controle el ciclo de
vida de la transacción (commit/rollback) según el caso de uso.
"""

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .models import (
    SocialMedia, Forum, Thread, Message, DynamicTopic,
    MessageVersion, Schedule, Snapshot,
)


def _ultima_version_limpia():
    """Subquery correlacionada: el `clean_message_mv` más reciente de un mensaje.

    El texto limpio no vive en `messages` sino en `message_versions`, con una
    fila por pipeline de preprocesamiento aplicado. Devuelve NULL si el mensaje
    todavía no fue preprocesado.

    Ordena por `date_mv`, que registra cuándo se procesó ese mensaje con ese
    pipeline. La fecha no puede salir del pipeline: el mismo pipeline se aplica
    a distintos conjuntos de mensajes en distintos momentos.
    """
    return (
        select(MessageVersion.clean_message_mv)
        .where(MessageVersion.id_m == Message.id_m)
        .order_by(MessageVersion.date_mv.desc())
        .limit(1)
        .correlate(Message)
        .scalar_subquery()
    )


# ============================================================
# LECTURA
# ============================================================

def listar_social_media(session: Session):
    """Todas las redes sociales registradas."""
    return session.query(SocialMedia).order_by(SocialMedia.id_sm).all()


def listar_foros(session: Session):
    """
    Foros con su red social y cantidad de threads.
    Equivalente al JOIN + COUNT que tenías en op_ver_foros().
    """
    return (
        session.query(
            Forum.id_f,
            SocialMedia.name_sm.label("red_social"),
            Forum.name_f.label("foro"),
            func.count(Thread.id_t).label("threads"),
            Forum.last_update_f.label("ultima_actualizacion"),
        )
        .join(SocialMedia, SocialMedia.id_sm == Forum.id_sm)
        .outerjoin(Thread, Thread.id_f == Forum.id_f)
        .group_by(Forum.id_f, SocialMedia.name_sm, Forum.name_f, Forum.last_update_f)
        .order_by(Forum.id_f)
        .all()
    )


def listar_threads_de_foro(session: Session, id_f: int):
    """
    Threads de un foro puntual, con cantidad de mensajes y rango de fechas.
    Equivalente a la segunda query de op_ver_threads().
    """
    return (
        session.query(
            Thread.id_t,
            Thread.name_t.label("thread"),
            func.count(Message.id_m).label("mensajes"),
            func.min(Message.date_m).label("primer_mensaje"),
            func.max(Message.date_m).label("ultimo_mensaje"),
            Thread.last_update_t.label("ultima_actualizacion"),
        )
        .outerjoin(Message, Message.id_t == Thread.id_t)
        .filter(Thread.id_f == id_f)
        .group_by(Thread.id_t, Thread.name_t, Thread.last_update_t)
        .order_by(func.max(Message.date_m).desc())
        .all()
    )


def listar_mensajes_de_thread(session: Session, id_t: int, limit: int = 20, offset: int = 0):
    """
    Mensajes paginados de un thread, ordenados por fecha ascendente.

    Devuelve el texto original (`mensaje`) y, si ya fue preprocesado, su
    versión limpia más reciente (`mensaje_limpio`, NULL si no la tiene).
    """
    return (
        session.query(
            Message.id_m,
            Message.date_m,
            Message.message_m.label("mensaje"),
            _ultima_version_limpia().label("mensaje_limpio"),
        )
        .filter(Message.id_t == id_t)
        .order_by(Message.date_m.asc())
        .limit(limit)
        .offset(offset)
        .all()
    )


def buscar_en_mensajes(session: Session, termino: str, limite: int = 50):
    """
    Busca `termino` dentro del texto original del mensaje (LIKE %termino%) y
    lo devuelve junto con su contexto (red social, foro, thread).

    Busca sobre `message_m` y no sobre el texto limpio a propósito: el limpio
    solo existe para los mensajes ya preprocesados, así que buscar ahí dejaría
    afuera a todos los demás.
    """
    patron = f"%{termino}%"
    return (
        session.query(
            Message.id_m,
            SocialMedia.name_sm.label("red_social"),
            Forum.name_f.label("foro"),
            Thread.name_t.label("thread"),
            Message.date_m.label("fecha"),
            Message.message_m.label("mensaje"),
        )
        .join(Thread, Thread.id_t == Message.id_t)
        .join(Forum, Forum.id_f == Thread.id_f)
        .join(SocialMedia, SocialMedia.id_sm == Forum.id_sm)
        .filter(Message.message_m.like(patron))
        .order_by(Message.date_m.desc())
        .limit(limite)
        .all()
    )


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

def crear_mensaje(session: Session, id_t: int, message_m: str, date_m):
    """
    Inserta un mensaje nuevo en un thread existente.
    No hace commit: quien llama decide cuándo confirmar la transacción,
    para poder agrupar varias escrituras en una sola operación atómica.

    Solo guarda el texto original: la versión limpia se genera después, en
    `message_versions`, atada a una versión de stop words.
    """
    nuevo = Message(
        id_t=id_t,
        message_m=message_m,
        date_m=date_m,
    )
    session.add(nuevo)
    session.flush()  # para que nuevo.id_m quede disponible sin necesidad de commit
    return nuevo


def crear_thread(session: Session, id_f: int, name_t: str, last_update_t):
    """Crea un thread nuevo dentro de un foro existente."""
    nuevo = Thread(id_f=id_f, name_t=name_t, last_update_t=last_update_t)
    session.add(nuevo)
    session.flush()
    return nuevo


# ============================================================
# SNAPSHOT
# ============================================================

def listar_snapshots(session: Session):
    """Todos los snapshots, del más reciente al más viejo."""
    return session.query(Snapshot).order_by(Snapshot.id_ss.desc()).all()


def obtener_snapshot(session: Session, id_ss: int):
    """Un snapshot por su PK. Devuelve None si no existe."""
    return session.query(Snapshot).filter(Snapshot.id_ss == id_ss).one_or_none()


def crear_snapshot(session: Session, name_ss: str, desc_ss: str | None = None):
    """
    Fija un corte reproducible del corpus: los mensajes hasta el `id_m` más alto
    que exista en este momento.

    Reemplaza a la vieja base congelada. En vez de copiar 12M de filas a otra
    base, se guarda el límite y los experimentos filtran por él. El corte es por
    orden de inserción y no por fecha del mensaje: un scrape puede traer mensajes
    viejos y entran igual con `id_m` alto. El rango de fechas, cuando hace falta,
    va aparte en `run.params_r`.

    `msg_qtty_ss` se calcula una sola vez, acá, y no se recalcula nunca: es un
    cache para no barrer la tabla entera cada vez que se lista un snapshot. Si
    alguien borra mensajes por debajo del corte, esa cuenta queda mintiendo.

    El COUNT recorre la tabla de mensajes, así que tarda unos segundos. Es el
    precio de crear un snapshot, y se paga una vez.

    No hace commit: el llamador controla la transacción.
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
        # La fecha la pone la base y no Python: así todas las marcas de tiempo
        # del sistema salen del mismo reloj, sin depender de la zona horaria que
        # tenga configurada el contenedor que haya originado la llamada.
        date_ss=func.now(),
    )
    session.add(nuevo)
    session.flush()  # id_ss queda disponible sin commit
    return nuevo


def mensajes_de_snapshot(session: Session, id_ss: int):
    """
    Query de los mensajes que entran en un snapshot, sin ejecutar.

    Es el filtro que reemplaza a la base congelada: quien la reciba le agrega sus
    propias condiciones antes de correrla. Con `id_ss` en None devuelve el corpus
    entero, que es lo que hace un run sin snapshot asociado.
    """
    query = session.query(Message)
    if id_ss is None:
        return query
    snap = obtener_snapshot(session, id_ss)
    if snap is None:
        raise ValueError(f"El snapshot {id_ss} no existe")
    return query.filter(Message.id_m <= snap.max_id_m_ss)


# ============================================================
# SCHEDULE
# ============================================================

def listar_schedules(session: Session):
    """
    Todos los schedules registrados, junto con el nombre de la red social
    a la que pertenecen.
    """
    return (
        session.query(
            Schedule.id_schedule,
            SocialMedia.name_sm.label("red_social"),
            Schedule.id_sm,
            Schedule.service_s,
            Schedule.enabled_s,
            Schedule.window_start_time_s,
            Schedule.last_run_s,
            Schedule.status_s,
        )
        .join(SocialMedia, SocialMedia.id_sm == Schedule.id_sm)
        .order_by(Schedule.id_schedule)
        .all()
    )


def obtener_schedule(session: Session, id_schedule: int):
    """
    Detalle de un schedule por su PK.
    Devuelve None si no existe.
    """
    return (
        session.query(
            Schedule.id_schedule,
            SocialMedia.name_sm.label("red_social"),
            Schedule.id_sm,
            Schedule.service_s,
            Schedule.enabled_s,
            Schedule.window_start_time_s,
            Schedule.last_run_s,
            Schedule.status_s,
        )
        .join(SocialMedia, SocialMedia.id_sm == Schedule.id_sm)
        .filter(Schedule.id_schedule == id_schedule)
        .one_or_none()
    )


def crear_schedule(
    session: Session,
    id_sm: int,
    service_s: str,
    enabled_s: bool = True,
    window_start_time_s=None,
    status_s: str | None = None,
):
    """
    Inserta un schedule nuevo para una red social.
    No hace commit: el llamador controla la transacción.
    Lanza IntegrityError si id_sm ya tiene un schedule (UNIQUE).

    Si no se indica `status_s`, la columna queda librada a su default ('READY')
    en vez de recibir un NULL explícito: `status_s` es NOT NULL, y un schedule
    nuevo nace justamente pendiente de ejecutar.
    """
    nuevo = Schedule(
        id_sm=id_sm,
        service_s=service_s,
        enabled_s=enabled_s,
        window_start_time_s=window_start_time_s,
        **({"status_s": status_s} if status_s is not None else {}),
    )
    session.add(nuevo)
    session.flush()  # id_schedule queda disponible sin commit
    return nuevo


def actualizar_schedule(
    session: Session,
    id_schedule: int,
    **campos,
):
    """
    Actualiza los campos indicados de un schedule existente.
    Campos modificables: service_s, enabled_s, window_start_time_s, status_s.
    No hace commit: el llamador controla la transacción.
    Devuelve el objeto actualizado, o None si no existe.
    """
    schedule = session.query(Schedule).filter(Schedule.id_schedule == id_schedule).one_or_none()
    if schedule is None:
        return None
    campos_permitidos = {"service_s", "enabled_s", "window_start_time_s", "status_s"}
    for campo, valor in campos.items():
        if campo in campos_permitidos:
            setattr(schedule, campo, valor)
    session.flush()
    return schedule