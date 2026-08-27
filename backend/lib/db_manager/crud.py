"""
Funciones de acceso a datos (capa "CRUD").

Estas son las funciones que, más adelante, los endpoints de la API van
a llamar. Por ahora se pueden probar directo desde una consola Python
o un script, sin necesidad de tener el servidor HTTP corriendo.

Convención: cada función recibe una `session` ya abierta (no la crea
ni la cierra ella misma) para que quien la llama controle el ciclo de
vida de la transacción (commit/rollback) según el caso de uso.
"""

import random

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
    """Base compartida de filtros para el muestreo y el conteo. Sin columnas
    todavía: cada llamador decide qué traer (ver `muestrear_mensajes`).

    Los joins hacia thread/forum se agregan SOLO si hay que filtrar por red
    social. Cuando no se filtra no aportan nada —todo mensaje cuelga de alguna
    red— pero cambian el plan: el optimizador entra por `forum`, baja a
    `thread` y llega a `messages` por `id_t`, resolviendo `date_m` fila por
    fila en vez de usar `ix_messages_date_m`. Medido sobre el corpus real,
    contar un rango de un año pasaba de ~1 s a ~50 s por tener los joins
    puestos siempre.

    Tampoco se joinea `social_media`: `forum.id_sm` ya es la FK, así que
    filtrar por ahí evita una tabla más en el plan.
    """
    query = session.query(Message.id_m)

    if id_sm is not None:
        query = (
            query
            .join(Thread, Thread.id_t == Message.id_t)
            .join(Forum, Forum.id_f == Thread.id_f)
            .filter(Forum.id_sm == id_sm)
        )

    if fecha_inicio is not None:
        query = query.filter(Message.date_m >= fecha_inicio)
    if fecha_fin is not None:
        query = query.filter(Message.date_m <= fecha_fin)
    return query


def contar_mensajes_filtrados(
    session: Session,
    fecha_inicio=None,
    fecha_fin=None,
    id_sm: int | None = None,
):
    """
    Cantidad de mensajes que cumplen los filtros de fecha y/o red social.

    Reutiliza `_query_mensajes_filtrados` (la misma base que usa
    `muestrear_mensajes`) para que el número que ve el usuario antes de
    muestrear coincida exactamente con el universo del que después se va a
    elegir la muestra. Cuando hay filtro de red social los joins son hacia el
    lado "uno" de la relación (thread -> forum), así que no hay fan-out y
    `.count()` es seguro sin necesitar DISTINCT.
    """
    return _query_mensajes_filtrados(session, fecha_inicio, fecha_fin, id_sm).count()


# Cuántos IDs candidatos se sortean por cada mensaje pedido. Con el corpus
# actual (~93% de densidad en id_m) un factor de 20 llena la muestra de una
# pasada incluso con filtros que dejan afuera el 90% de las filas.
CANDIDATOS_POR_MENSAJE = 20


def _elegir_ids_al_azar(
    session: Session,
    fecha_inicio=None,
    fecha_fin=None,
    id_sm: int | None = None,
    cantidad: int = 50,
) -> list[int]:
    """
    Elige `cantidad` id_m al azar entre los que cumplen el filtro.

    No usa ORDER BY RAND(): eso obliga a generar un número aleatorio para cada
    una de las filas candidatas y ordenarlas todas para quedarse con unas
    pocas. Sobre el corpus entero medía más de 55 s, aun trayendo solo `id_m`.

    En su lugar sortea IDs en el rango de la PK y los busca directo. Como id_m
    es autoincrement y casi denso, la mayoría existe; se piden de más para
    absorber los huecos y las filas que el filtro descarta. Esa búsqueda por
    PK tarda menos de un segundo.

    Si el filtro es tan selectivo que el sorteo no llega a llenar la muestra
    (por ejemplo un año viejo, con pocos miles de mensajes), cae al ORDER BY
    RAND() de siempre — que sobre un conjunto chico es instantáneo.
    """
    max_id = session.query(func.max(Message.id_m)).scalar()
    if max_id is None:
        return []

    cuantos = min(cantidad * CANDIDATOS_POR_MENSAJE, max_id)
    candidatos = random.sample(range(1, max_id + 1), cuantos)

    ids = [
        fila[0]
        for fila in _query_mensajes_filtrados(session, fecha_inicio, fecha_fin, id_sm)
        .filter(Message.id_m.in_(candidatos))
        .limit(cantidad)
        .all()
    ]
    if len(ids) >= cantidad:
        return ids

    return [
        fila[0]
        for fila in _query_mensajes_filtrados(session, fecha_inicio, fecha_fin, id_sm)
        .order_by(func.rand())
        .limit(cantidad)
        .all()
    ]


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
    1) Se eligen los `id_m` (columna angosta, indexada) con
       `_elegir_ids_al_azar`. Si se ordenara por RAND() la query con todas las
       columnas —en particular `message_m`, que es TEXT—, MySQL/MariaDB
       necesita armar una tabla temporal en disco con el texto completo de
       cada fila candidata antes de poder ordenarla.
    2) Con los IDs ya elegidos, se trae el detalle completo (JOIN + texto)
       solo para esas filas.
    """
    ids_muestreados = _elegir_ids_al_azar(session, fecha_inicio, fecha_fin, id_sm, cantidad)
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


def _conteo_mensajes_por_thread(fecha_inicio=None, fecha_fin=None):
    """
    Subquery: cantidad de mensajes por thread, agrupando ANTES de tocar
    threads/forums/social_media.

    Esta es la optimización clave para las estadísticas por foro/red social:
    en vez de unir la tabla completa de `messages` (la más grande, por lejos)
    contra las tablas de dimensión y recién ahí agrupar, primero se agrupa
    `messages` por `id_t` —columna angosta e indexada— sola. El resultado
    tiene una fila por thread (miles, no millones), así que el join contra
    threads/forums que viene después es liviano: se está uniendo una tabla
    chica con otra tabla chica, nunca con `messages` entera.
    """
    query = select(Message.id_t, func.count(Message.id_m).label("cnt")).group_by(Message.id_t)
    if fecha_inicio is not None:
        query = query.where(Message.date_m >= fecha_inicio)
    if fecha_fin is not None:
        query = query.where(Message.date_m <= fecha_fin)
    return query.subquery()


def _conteo_mensajes_por_thread_y_anio(fecha_inicio=None, fecha_fin=None):
    """
    Igual que `_conteo_mensajes_por_thread`, pero agrupando también por año.
    Sigue habiendo una sola pasada por `messages`, con muchas menos filas de
    salida que mensajes (una por combinación thread/año), lo que mantiene
    liviano el join contra threads/forums que se hace después para filtrar
    por red social.
    """
    anio = func.year(Message.date_m).label("anio")
    query = select(Message.id_t, anio, func.count(Message.id_m).label("cnt")).group_by(
        Message.id_t, anio
    )
    if fecha_inicio is not None:
        query = query.where(Message.date_m >= fecha_inicio)
    if fecha_fin is not None:
        query = query.where(Message.date_m <= fecha_fin)
    return query.subquery()


def estadisticas_mensajes_por_anio(session: Session, id_sm: int | None = None, fecha_inicio=None, fecha_fin=None):
    """
    Cantidad de mensajes agrupados por año, opcionalmente filtrados por red
    social y/o una franja de fechas. Pensado para alimentar un gráfico
    (torta, barras) de la distribución temporal del corpus.
    """
    if id_sm is None:
        # Sin filtro de red social no hace falta tocar threads/forums: se
        # agrupa `messages` directo por año, en una sola pasada sobre la
        # tabla grande. El filtro de fecha va en el WHERE de esa misma
        # pasada, no cambia el plan.
        anio = func.year(Message.date_m).label("anio")
        query = session.query(anio, func.count(Message.id_m).label("cantidad"))
        if fecha_inicio is not None:
            query = query.filter(Message.date_m >= fecha_inicio)
        if fecha_fin is not None:
            query = query.filter(Message.date_m <= fecha_fin)
        return query.group_by(anio).order_by(anio).all()

    # Con filtro de red social: se pre-agrega por (thread, año) —aplicando
    # ahí mismo el filtro de fecha— y el join contra threads/forums para
    # filtrar por id_sm ocurre sobre ese resultado ya reducido, no sobre
    # `messages` fila por fila.
    conteo_sq = _conteo_mensajes_por_thread_y_anio(fecha_inicio, fecha_fin)
    return (
        session.query(
            conteo_sq.c.anio.label("anio"),
            func.sum(conteo_sq.c.cnt).label("cantidad"),
        )
        .select_from(conteo_sq)
        .join(Thread, Thread.id_t == conteo_sq.c.id_t)
        .join(Forum, Forum.id_f == Thread.id_f)
        .filter(Forum.id_sm == id_sm)
        .group_by(conteo_sq.c.anio)
        .order_by(conteo_sq.c.anio)
        .all()
    )


def estadisticas_mensajes_por_red_social(session: Session, fecha_inicio=None, fecha_fin=None):
    """
    Cantidad de mensajes por red social, opcionalmente acotada a una franja de
    fechas. Complementa la estadística por año para armar, por ejemplo, un
    gráfico de torta de participación por red.

    Se apoya en `_conteo_mensajes_por_thread`: el filtro de fecha se aplica
    dentro de esa subquery (sobre `messages`, con su propio índice), y el
    join hacia forum/social_media se hace sobre el resultado ya agrupado por
    thread, no sobre cada mensaje.
    """
    conteo_sq = _conteo_mensajes_por_thread(fecha_inicio, fecha_fin)
    return (
        session.query(
            SocialMedia.name_sm.label("red_social"),
            func.sum(conteo_sq.c.cnt).label("cantidad"),
        )
        .select_from(SocialMedia)
        .join(Forum, Forum.id_sm == SocialMedia.id_sm)
        .join(Thread, Thread.id_f == Forum.id_f)
        .join(conteo_sq, conteo_sq.c.id_t == Thread.id_t)
        .group_by(SocialMedia.name_sm)
        .order_by(func.sum(conteo_sq.c.cnt).desc())
        .all()
    )


def estadisticas_mensajes_por_foro(
    session: Session,
    id_sm: int,
    fecha_inicio=None,
    fecha_fin=None,
):
    """
    Cantidad de mensajes por foro dentro de UNA red social puntual,
    opcionalmente acotada a una franja de fechas.

    Es el "nivel de abajo" de `estadisticas_mensajes_por_red_social`: cuando
    el usuario ya eligió una red social en el gráfico de torta, en vez de
    seguir mostrando un solo gajo (esa red social contra sí misma) tiene más
    sentido desglosar cómo se reparten sus mensajes entre sus distintos
    foros. Misma optimización: se agrupa por thread antes de tocar forum.
    """
    conteo_sq = _conteo_mensajes_por_thread(fecha_inicio, fecha_fin)
    return (
        session.query(
            Forum.name_f.label("foro"),
            func.sum(conteo_sq.c.cnt).label("cantidad"),
        )
        .select_from(Forum)
        .join(Thread, Thread.id_f == Forum.id_f)
        .join(conteo_sq, conteo_sq.c.id_t == Thread.id_t)
        .filter(Forum.id_sm == id_sm)
        .group_by(Forum.name_f)
        .order_by(func.sum(conteo_sq.c.cnt).desc())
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