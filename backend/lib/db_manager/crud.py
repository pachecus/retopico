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
    MessageVersion, Schedule, Preprocessing, PipelineSequence,
    PreprocessingPipeline,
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

def listar_modulos_preprocesamiento(session: Session):
    """Módulos + cantidad de pipelines donde aparecen, para la columna 'usado en N pipelines'."""
    return (
        session.query(
            Preprocessing.id_p, Preprocessing.name_p, Preprocessing.version_p,
            Preprocessing.desc_p, Preprocessing.date_p,
            func.count(PipelineSequence.id_pp).label("pipelines_count"),
        )
        .outerjoin(PipelineSequence, PipelineSequence.id_p == Preprocessing.id_p)
        .group_by(Preprocessing.id_p)
        .order_by(Preprocessing.name_p)
        .all()
    )

def obtener_modulo_preprocesamiento(session: Session, id_p: int):
    return session.query(Preprocessing).filter(Preprocessing.id_p == id_p).one_or_none()

def listar_pipelines(session: Session):
    return (
        session.query(
            PreprocessingPipeline.id_pp, PreprocessingPipeline.name_pp,
            PreprocessingPipeline.desc_pp,
            func.count(PipelineSequence.id_p).label("steps_count"),
        )
        .outerjoin(PipelineSequence, PipelineSequence.id_pp == PreprocessingPipeline.id_pp)
        .group_by(PreprocessingPipeline.id_pp)
        .order_by(PreprocessingPipeline.name_pp)
        .all()
    )

def obtener_pipeline_con_pasos(session: Session, id_pp: int):
    """Pipeline + sus pasos ordenados por order_ps, con el detalle del módulo (join a Preprocessing)."""
    pipeline = (
        session.query(PreprocessingPipeline)
        .filter(PreprocessingPipeline.id_pp == id_pp)
        .one_or_none()
    )
    if pipeline is None:
        return None
    pasos = (
        session.query(
            PipelineSequence.order_ps, Preprocessing.id_p, Preprocessing.name_p,
            Preprocessing.version_p, Preprocessing.params_p,
        )
        .join(Preprocessing, Preprocessing.id_p == PipelineSequence.id_p)
        .filter(PipelineSequence.id_pp == id_pp)
        .order_by(PipelineSequence.order_ps)
        .all()
    )
    return pipeline, pasos


# ============================================================
# PREPROCESAMIENTO — ESCRITURA
# ============================================================

def crear_modulo_preprocesamiento(
    session: Session,
    name_p: str,
    version_p: str,
    desc_p: str | None = None,
    params_p: dict | None = None,
    date_p=None,
):
    """Da de alta un módulo nuevo en el catálogo de preprocesamiento.
    No hace commit: el llamador controla la transacción."""
    nuevo = Preprocessing(
        name_p=name_p,
        version_p=version_p,
        desc_p=desc_p,
        params_p=params_p,
        date_p=date_p,
    )
    session.add(nuevo)
    session.flush()  # para que nuevo.id_p quede disponible sin necesidad de commit
    return nuevo


def actualizar_modulo_preprocesamiento(session: Session, id_p: int, **campos):
    """
    Actualiza los campos indicados de un módulo existente.
    Campos modificables: name_p, desc_p, version_p, params_p.
    `date_p` no se toca acá a propósito: es fijo, registra cuándo se definió
    el paso y no debería cambiar al editarlo.
    Devuelve el objeto actualizado, o None si no existe.
    """
    modulo = session.query(Preprocessing).filter(Preprocessing.id_p == id_p).one_or_none()
    if modulo is None:
        return None
    campos_permitidos = {"name_p", "desc_p", "version_p", "params_p"}
    for campo, valor in campos.items():
        if campo in campos_permitidos:
            setattr(modulo, campo, valor)
    session.flush()
    return modulo


def eliminar_modulo_preprocesamiento(session: Session, id_p: int):
    """
    Borra un módulo del catálogo. Lanza ValueError si el módulo está en uso
    en algún pipeline (hay que sacarlo de la secuencia antes de borrarlo, para
    no dejar pipelines con pasos huérfanos).
    Devuelve el objeto borrado, o None si no existía.
    """
    modulo = session.query(Preprocessing).filter(Preprocessing.id_p == id_p).one_or_none()
    if modulo is None:
        return None
    en_uso = session.query(PipelineSequence).filter(PipelineSequence.id_p == id_p).count()
    if en_uso:
        raise ValueError(
            f"El módulo {id_p} está en uso en {en_uso} pipeline(s); sacalo de ahí antes de borrarlo."
        )
    session.delete(modulo)
    session.flush()
    return modulo


def crear_pipeline(session: Session, name_pp: str, desc_pp: str | None = None):
    """
    Crea un pipeline nuevo, sin pasos. Los pasos se agregan después con
    `reemplazar_secuencia_pipeline`.
    No hace commit: el llamador controla la transacción.
    """
    nuevo = PreprocessingPipeline(name_pp=name_pp, desc_pp=desc_pp)
    session.add(nuevo)
    session.flush()  # para que nuevo.id_pp quede disponible sin necesidad de commit
    return nuevo


def actualizar_pipeline(session: Session, id_pp: int, **campos):
    """
    Actualiza name_pp / desc_pp de un pipeline existente.
    Devuelve el objeto actualizado, o None si no existe.
    """
    pipeline = (
        session.query(PreprocessingPipeline)
        .filter(PreprocessingPipeline.id_pp == id_pp)
        .one_or_none()
    )
    if pipeline is None:
        return None
    campos_permitidos = {"name_pp", "desc_pp"}
    for campo, valor in campos.items():
        if campo in campos_permitidos:
            setattr(pipeline, campo, valor)
    session.flush()
    return pipeline


def eliminar_pipeline(session: Session, id_pp: int):
    """
    Borra un pipeline junto con su secuencia de pasos. Lanza ValueError si el
    pipeline ya tiene mensajes procesados (`message_versions`) o runs
    asociados, para no perder trazabilidad de resultados ya generados.
    Devuelve el objeto borrado, o None si no existía.
    """
    pipeline = (
        session.query(PreprocessingPipeline)
        .filter(PreprocessingPipeline.id_pp == id_pp)
        .one_or_none()
    )
    if pipeline is None:
        return None
    if pipeline.messages_clean_n or pipeline.run_n:
        raise ValueError(
            f"El pipeline {id_pp} ya tiene mensajes procesados o runs asociados; no se puede borrar."
        )
    session.query(PipelineSequence).filter(PipelineSequence.id_pp == id_pp).delete()
    session.delete(pipeline)
    session.flush()
    return pipeline


def reemplazar_secuencia_pipeline(session: Session, id_pp: int, secuencia: list[int]):
    """
    Reemplaza por completo la secuencia de pasos de un pipeline.

    `secuencia` es una lista ordenada de `id_p`; la posición en la lista
    define `order_ps` (empezando en 1). Cubre en una sola operación los casos
    de agregar, quitar y reordenar pasos: siempre se manda la lista final
    deseada.

    No permite módulos repetidos, porque la PK de `pipeline_sequence` es
    (id_p, id_pp): un mismo módulo no puede aparecer dos veces en el mismo
    pipeline. Tampoco permite `id_p` que no existan en el catálogo.

    Borra la secuencia anterior y crea la nueva dentro de la misma
    transacción (no hace commit acá), para no dejar el pipeline en un estado
    intermedio si algo falla a mitad de camino.

    Devuelve el pipeline, o None si no existe.
    """
    pipeline = (
        session.query(PreprocessingPipeline)
        .filter(PreprocessingPipeline.id_pp == id_pp)
        .one_or_none()
    )
    if pipeline is None:
        return None

    if len(secuencia) != len(set(secuencia)):
        raise ValueError("Un mismo módulo no puede aparecer más de una vez en el pipeline.")

    if secuencia:
        existentes = {
            id_p
            for (id_p,) in session.query(Preprocessing.id_p)
            .filter(Preprocessing.id_p.in_(secuencia))
            .all()
        }
        faltantes = set(secuencia) - existentes
        if faltantes:
            raise ValueError(f"Módulo(s) inexistente(s): {sorted(faltantes)}")

    session.query(PipelineSequence).filter(PipelineSequence.id_pp == id_pp).delete()
    session.flush()
    for orden, id_p in enumerate(secuencia, start=1):
        session.add(PipelineSequence(id_p=id_p, id_pp=id_pp, order_ps=orden))
    session.flush()
    return pipeline


# ============================================================
# SANDBOX — Comparador de mensajes (antes/después de un pipeline)
# ============================================================

def _query_mensajes_procesados(
    session: Session,
    id_pp: int,
    fecha_inicio=None,
    fecha_fin=None,
    id_sm: int | None = None,
):
    """Base compartida: mensajes que ya tienen una versión limpia para el
    pipeline `id_pp` dado, con los mismos filtros que `_query_mensajes_filtrados`
    (fecha, red social). El JOIN a `MessageVersion` es lo que restringe el
    universo a "ya procesados por este pipeline" en vez de todo el corpus."""
    query = (
        session.query(Message.id_m)
        .join(MessageVersion, (MessageVersion.id_m == Message.id_m) & (MessageVersion.id_pp == id_pp))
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


def contar_mensajes_procesados(
    session: Session,
    id_pp: int,
    fecha_inicio=None,
    fecha_fin=None,
    id_sm: int | None = None,
):
    """Cantidad de mensajes ya procesados por el pipeline `id_pp`, dentro del
    filtro dado. Análogo a `contar_mensajes_filtrados` pero acotado a lo que
    ya tiene `message_versions` para ese pipeline (universo del sandbox)."""
    return _query_mensajes_procesados(session, id_pp, fecha_inicio, fecha_fin, id_sm).count()


def muestrear_comparacion_mensajes(
    session: Session,
    id_pp: int,
    fecha_inicio=None,
    fecha_fin=None,
    id_sm: int | None = None,
    cantidad: int = 10,
):
    """
    Muestra aleatoria de mensajes ya procesados por el pipeline `id_pp`,
    devolviendo el texto original (`message_m`) y el limpio
    (`clean_message_mv`) lado a lado, para el split-screen del sandbox.

    Mismo patrón en dos pasos que `muestrear_mensajes`: primero se eligen
    los IDs por RAND() sobre una columna angosta, después se trae el detalle
    completo (los dos textos) solo para esos IDs.
    """
    ids_muestreados = [
        fila[0]
        for fila in _query_mensajes_procesados(session, id_pp, fecha_inicio, fecha_fin, id_sm)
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
            Message.message_m.label("mensaje_original"),
            MessageVersion.clean_message_mv.label("mensaje_limpio"),
            MessageVersion.date_mv.label("fecha_procesado"),
        )
        .join(Thread, Thread.id_t == Message.id_t)
        .join(Forum, Forum.id_f == Thread.id_f)
        .join(SocialMedia, SocialMedia.id_sm == Forum.id_sm)
        .join(MessageVersion, (MessageVersion.id_m == Message.id_m) & (MessageVersion.id_pp == id_pp))
        .filter(Message.id_m.in_(ids_muestreados))
        .all()
    )