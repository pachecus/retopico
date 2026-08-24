"""
Funciones de acceso a datos (capa "CRUD").

Estas son las funciones que, más adelante, los endpoints de la API van
a llamar. Por ahora se pueden probar directo desde una consola Python
o un script, sin necesidad de tener el servidor HTTP corriendo.

Convención: cada función recibe una `session` ya abierta (no la crea
ni la cierra ella misma) para que quien la llama controle el ciclo de
vida de la transacción (commit/rollback) según el caso de uso.
"""

from datetime import timedelta

from sqlalchemy import func, or_, select, text
from sqlalchemy.orm import Session, joinedload

from .models import (
    SocialMedia, Forum, Thread, Message, DynamicTopic,
    MessageVersion, Schedule, Snapshot, Run, Model, PreprocessingPipeline,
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


# ============================================================
# RUN
# ============================================================

def _run_con_nombres(session: Session):
    """Query de runs con sus relaciones ya cargadas.

    Con `joinedload` en vez de lazy loading: la vista muestra el nombre del
    pipeline, del modelo y del snapshot de cada corrida, y sin esto cada fila
    dispararía cuatro consultas más.
    """
    return session.query(Run).options(
        joinedload(Run.preprocessing_pipeline_1),
        joinedload(Run.model_1),
        joinedload(Run.snapshot_1),
        joinedload(Run.user_1),
    )


def listar_runs(session: Session):
    """Todas las corridas, de la más nueva a la más vieja."""
    return _run_con_nombres(session).order_by(Run.id_r.desc()).all()


def obtener_run(session: Session, id_r: int):
    """Una corrida por su PK. Devuelve None si no existe."""
    return _run_con_nombres(session).filter(Run.id_r == id_r).one_or_none()


# ============================================================
# CATÁLOGOS
# ============================================================
# Los usa el frontend para armar los combos: nadie elige un pipeline escribiendo
# su id.

def listar_pipelines(session: Session):
    """Pipelines de preprocesamiento disponibles."""
    return (
        session.query(PreprocessingPipeline)
        .order_by(PreprocessingPipeline.id_pp)
        .all()
    )


def listar_modelos(session: Session):
    """Modelos de tópicos disponibles."""
    return session.query(Model).order_by(Model.id_mdl).all()


def crear_run(
    session: Session,
    id_pp: int,
    id_mdl: int | None = None,
    id_ss: int | None = None,
    id_u: int | None = None,
    desc_r: str | None = None,
    params_r: dict | None = None,
):
    """
    Encola una corrida nueva. No hace commit: el llamador controla la transacción.

    `status_r` no se toca: queda librada a su default ('READY'), que es lo que
    hace que el orquestador de procesamiento la levante en su próximo ciclo.
    Encolar es, literalmente, insertar la fila.

    `date_r` tampoco: la sella el orquestador al empezar a ejecutar, porque
    interesa cuándo corrió y no cuándo se pidió.

    Lanza IntegrityError si `id_pp`, `id_mdl` o `id_ss` no existen.
    """
    nuevo = Run(
        id_pp=id_pp,
        id_mdl=id_mdl,
        id_ss=id_ss,
        id_u=id_u,
        desc_r=desc_r,
        params_r=params_r,
    )
    session.add(nuevo)
    session.flush()  # id_r queda disponible sin commit
    return nuevo


# ============================================================
# ORQUESTACIÓN
# ============================================================
# Las que usan los dos orquestadores para tomar trabajo y marcar su resultado.
# Viven acá y no en `orchestrators/` porque nadie toca MariaDB salvo db_manager.
#
# Los cooldowns NO son parámetros de la base: llegan desde el orquestador, que
# los tiene como constantes de módulo. Acá sólo se aplican.

def _antes_de(cooldown: timedelta):
    """Momento a partir del cual algo terminado hace `cooldown` ya lo cumplió.

    La resta la hace la base y no Python: así el cooldown se mide contra el mismo
    reloj con el que se escribió `last_run_s`, sin depender de la zona horaria
    que tenga el contenedor que hace la pregunta.
    """
    segundos = int(cooldown.total_seconds())
    return func.date_sub(func.now(), text(f"INTERVAL {segundos} SECOND"))


def recuperar_schedules_colgados(session: Session) -> int:
    """Pasa a INTERRUPTED todo schedule que haya quedado en RUNNING.

    Se llama al arrancar el orquestador, y sólo ahí. Con un solo worker por
    contenedor es correcto por construcción: si el proceso recién arranca, no hay
    nadie ejecutando nada, así que cualquier RUNNING es basura de una corrida que
    murió sin avisar. Sin esto esa fila queda trabada para siempre, porque el
    orquestador sólo levanta las que están en READY.
    """
    return (
        session.query(Schedule)
        .filter(Schedule.status_s == "RUNNING")
        .update({Schedule.status_s: "INTERRUPTED"}, synchronize_session=False)
    )


def rearmar_schedules(session: Session, cooldown_ok: timedelta,
                      cooldown_interrumpido: timedelta) -> int:
    """Devuelve a READY los schedules que ya cumplieron su cooldown.

    ERROR queda deliberadamente afuera: es terminal. Un job que falló por algo no
    controlado no se reintenta solo — alguien tiene que mirarlo y reactivarlo
    desde el frontend. Es la diferencia con INTERRUPTED, que sí se reintenta pero
    con un cooldown más largo.
    """
    total = 0
    for estado, cooldown in (("FINISHED", cooldown_ok),
                             ("INTERRUPTED", cooldown_interrumpido)):
        total += (
            session.query(Schedule)
            .filter(
                Schedule.status_s == estado,
                Schedule.last_run_s.isnot(None),
                Schedule.last_run_s < _antes_de(cooldown),
            )
            .update({Schedule.status_s: "READY"}, synchronize_session=False)
        )
    return total


def proximo_schedule(session: Session):
    """El próximo schedule a ejecutar, o None si no hay ninguno listo.

    Cuatro condiciones: que esté habilitado, que esté armado, que haya llegado su
    hora, y que no haya corrido ya hoy. La última es la que evita que un job con
    cooldown corto se dispare varias veces en el mismo día.
    """
    return (
        session.query(Schedule)
        .filter(
            Schedule.enabled_s.is_(True),
            Schedule.status_s == "READY",
            func.curtime() >= Schedule.window_start_time_s,
            or_(
                Schedule.last_run_s.is_(None),
                func.date(Schedule.last_run_s) < func.curdate(),
            ),
        )
        .order_by(Schedule.window_start_time_s)
        .first()
    )


def iniciar_schedule(session: Session, id_schedule: int) -> None:
    """Marca el schedule como RUNNING, que además de informar es el lock: sin
    esto, un scrape de seis horas se volvería a disparar en cada ciclo."""
    (
        session.query(Schedule)
        .filter(Schedule.id_schedule == id_schedule)
        .update({Schedule.status_s: "RUNNING"}, synchronize_session=False)
    )


def cerrar_schedule(session: Session, id_schedule: int, estado: str) -> None:
    """Cierra la corrida con su resultado y sella `last_run_s`.

    `last_run_s` se escribe acá y no al arrancar: el cooldown se mide desde que
    la corrida terminó, así que `last_run_s + cooldown` es la cuenta directa.
    """
    (
        session.query(Schedule)
        .filter(Schedule.id_schedule == id_schedule)
        .update({Schedule.status_s: estado, Schedule.last_run_s: func.now()},
                synchronize_session=False)
    )


def recuperar_runs_colgados(session: Session) -> int:
    """Pasa a INTERRUPTED todo run que haya quedado en RUNNING. Mismo criterio
    que `recuperar_schedules_colgados`, y también sólo al arrancar."""
    return (
        session.query(Run)
        .filter(Run.status_r == "RUNNING")
        .update({Run.status_r: "INTERRUPTED"}, synchronize_session=False)
    )


def proximo_run(session: Session):
    """El primero de la cola, o None si está vacía.

    A diferencia de `schedule`, acá no hay reloj ni cooldown: un run es de un solo
    uso. Se encola en READY desde la API y se atiende por orden de llegada.
    """
    return (
        session.query(Run)
        .filter(Run.status_r == "READY")
        .order_by(Run.id_r)
        .first()
    )


def iniciar_run(session: Session, id_r: int) -> None:
    """Toma el run de la cola. `date_r` se sella acá porque es cuándo se ejecutó,
    no cuándo se encoló."""
    (
        session.query(Run)
        .filter(Run.id_r == id_r)
        .update({Run.status_r: "RUNNING", Run.date_r: func.now()},
                synchronize_session=False)
    )


def cerrar_run(session: Session, id_r: int, estado: str) -> None:
    """Cierra el run con su resultado."""
    (
        session.query(Run)
        .filter(Run.id_r == id_r)
        .update({Run.status_r: estado}, synchronize_session=False)
    )