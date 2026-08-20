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
    MessageVersion, Schedule,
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


def _query_mensajes_filtrados(session: Session, fecha_inicio=None, fecha_fin=None, id_sm: int | None = None):
    """Base compartida de joins + filtros para el muestreo. Sin columnas
    todavía: cada llamador decide qué traer (ver `muestrear_mensajes`)."""
    query = (
        session.query(Message.id_m)
        .join(Thread, Thread.id_t == Message.id_t)
        .join(Forum, Forum.id_f == Thread.id_f)
        .join(SocialMedia, SocialMedia.id_sm == Forum.id_sm)
    )
    if fecha_inicio is not None:
        query = query.filter(Message.date_m >= fecha_inicio)
    if fecha_fin is not None:
        query = query.filter(Message.date_m <= fecha_fin)
    if id_sm is not None:
        query = query.filter(SocialMedia.id_sm == id_sm)
    return query


def contar_mensajes_filtrados(
    session: Session,
    fecha_inicio=None,
    fecha_fin=None,
    id_sm: int | None = None,
):
    """
    Cantidad de mensajes que cumplen los filtros de fecha y/o red social.

    Reutiliza `_query_mensajes_filtrados` (la misma base de joins que usa
    `muestrear_mensajes`) para que el número que ve el usuario antes de
    muestrear coincida exactamente con el universo del que después se va a
    elegir la muestra. Los joins son todos hacia el lado "uno" de la
    relación (thread -> forum -> social_media), así que no hay fan-out y
    `.count()` es seguro sin necesitar DISTINCT.
    """
    return _query_mensajes_filtrados(session, fecha_inicio, fecha_fin, id_sm).count()


def muestrear_mensajes(
    session: Session,
    fecha_inicio=None,
    fecha_fin=None,
    id_sm: int | None = None,
    cantidad: int = 50,
):
    """
    Devuelve una muestra aleatoria de mensajes (con su contexto de red social,
    foro y thread) que cumplen los filtros dados. Pensada para una vista
    rápida y representativa del corpus sin tener que recorrerlo entero.

    Se hace en dos pasos a propósito:
    1) Se ordena por RAND() una query que solo trae `id_m` (columna angosta,
       indexada). Si se ordenara por RAND() la query con todas las columnas
       —en particular `message_m`, que es TEXT—, MySQL/MariaDB necesita
       armar una tabla temporal en disco con el texto completo de cada fila
       candidata antes de poder ordenarla, lo cual es lento y en corpus
       grandes puede directamente agotar el timeout.
    2) Con los `cantidad` IDs ya elegidos, se trae el detalle completo
       (JOIN + texto) solo para esas filas.
    """
    ids_muestreados = [
        fila[0]
        for fila in _query_mensajes_filtrados(session, fecha_inicio, fecha_fin, id_sm)
        .order_by(func.rand())
        .limit(cantidad)
        .all()
    ]
    if not ids_muestreados:
        return []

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
        .filter(Message.id_m.in_(ids_muestreados))
        .all()
    )


def estadisticas_mensajes_por_anio(session: Session, id_sm: int | None = None):
    """
    Cantidad de mensajes agrupados por año, opcionalmente filtrados por red
    social. Pensado para alimentar un gráfico (torta, barras) de la
    distribución temporal del corpus.
    """
    anio = func.year(Message.date_m).label("anio")
    query = (
        session.query(
            anio,
            func.count(Message.id_m).label("cantidad"),
        )
        .join(Thread, Thread.id_t == Message.id_t)
        .join(Forum, Forum.id_f == Thread.id_f)
        .join(SocialMedia, SocialMedia.id_sm == Forum.id_sm)
    )
    if id_sm is not None:
        query = query.filter(SocialMedia.id_sm == id_sm)

    return query.group_by(anio).order_by(anio).all()


def estadisticas_mensajes_por_red_social(session: Session):
    """
    Cantidad de mensajes por red social. Complementa la estadística por año
    para armar, por ejemplo, un gráfico de torta de participación por red.
    """
    return (
        session.query(
            SocialMedia.name_sm.label("red_social"),
            func.count(Message.id_m).label("cantidad"),
        )
        .join(Forum, Forum.id_sm == SocialMedia.id_sm)
        .join(Thread, Thread.id_f == Forum.id_f)
        .join(Message, Message.id_t == Thread.id_t)
        .group_by(SocialMedia.name_sm)
        .order_by(func.count(Message.id_m).desc())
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
            Schedule.last_error_s,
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
            Schedule.last_error_s,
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
    """
    nuevo = Schedule(
        id_sm=id_sm,
        service_s=service_s,
        enabled_s=enabled_s,
        window_start_time_s=window_start_time_s,
        status_s=status_s,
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