"""Jobs de recolección (`schedule`): selección, lock, cierre, reset y parada."""

from datetime import time, timedelta

from sqlalchemy import case, func, or_, text
from sqlalchemy.orm import Session

from ..models import Schedule, SocialMedia
from ...dominio.estados import ERROR, FINISHED, INTERRUPTED, READY, RUNNING


# ============================================================
# SCHEDULE
# ============================================================

# A esta hora arranca el día: todo lo que quedó cerrado vuelve a READY. ERROR no,
# que es lo que persiste una parada hasta que alguien la levante.
HORA_RESET = time(0, 30)

# Hasta cuándo tiene sentido que un job arranque, contado desde su ventana. Pasada
# esa franja no arranca: reactivar tras una parada no relanza el día entero.
#
# Tiene que ser mayor que (HORA_RESET - la ventana más temprana), o ese job vence
# antes de que el reset lo habilite y no corre nunca.
MAX_EXECUTION_TIME = timedelta(hours=2)

_UN_DIA = timedelta(days=1)


def _desde_medianoche(hora: time) -> timedelta:
    """La hora del día como lo que va desde medianoche hasta ella."""
    return timedelta(hours=hora.hour, minutes=hora.minute, seconds=hora.second)


def ultima_ventana_valida(max_execution: timedelta = MAX_EXECUTION_TIME) -> time:
    """La hora más tardía que todavía deja entrar la franja entera en el día."""
    total = int((_UN_DIA - max_execution).total_seconds())
    return time(total // 3600, (total % 3600) // 60, total % 60)


def validar_ventana(hora_inicio: time | None,
                    max_execution: timedelta = MAX_EXECUTION_TIME,
                    hora_reset: time = HORA_RESET) -> str | None:
    """Por qué esta hora no sirve como ventana, o None si sirve. Detalle de los
    dos límites en el README del orquestador.

    - **La franja no cruza medianoche.** `proximo_schedule` arma el límite con
      `ADDTIME`, que no da la vuelta al día: 23:30 con franja de dos horas da
      `25:30:00`, que MariaDB acepta pero `CURTIME()` nunca alcanza. El job
      queda elegible sólo hasta las 23:59:59. Sin error y sin log.
    - **La franja tiene que sobrevivir al reset.** Un job con ventana anterior a
      `hora_reset` recién vuelve a READY a esa hora; si ya venció, no corre
      nunca. No pasa con los valores de hoy, pero se enciende si alguien mueve
      el reset.

    Devuelve texto y no lanza: quien llama decide si es un 400, una advertencia
    o una línea de log.
    """
    if hora_inicio is None:
        return None

    inicio = _desde_medianoche(hora_inicio)

    if inicio + max_execution > _UN_DIA:
        quedan = int((_UN_DIA - inicio).total_seconds()) // 60
        franja = int(max_execution.total_seconds()) // 60
        return (
            f"Una ventana a las {hora_inicio.strftime('%H:%M')} no entra en el día: "
            f"la franja termina después de medianoche y CURTIME() nunca pasa de "
            f"23:59:59, así que el job podría arrancar sólo durante {quedan} min "
            f"en vez de {franja}. La hora más tardía posible es "
            f"{ultima_ventana_valida(max_execution).strftime('%H:%M')}."
        )

    reset = _desde_medianoche(hora_reset)
    if inicio < reset and inicio + max_execution <= reset:
        return (
            f"Una ventana a las {hora_inicio.strftime('%H:%M')} vence antes del "
            f"reset de las {hora_reset.strftime('%H:%M')}, que es cuando el job "
            f"vuelve a READY: no llegaría a arrancar nunca."
        )

    return None


# --- Lectura ---

def listar_schedules(session: Session):
    """
    Todos los schedules registrados, junto con el nombre de la red social
    a la que pertenecen.

    Ordenados por hora de ventana y no por id: es el orden real en que corren,
    porque `proximo_schedule` elige por esa misma columna. El desempate por
    `id_schedule` no es de adorno — dos jobs a la misma hora quedarían en orden
    indefinido entre consultas, y el frontend usa el id como key de sus botones.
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
        .order_by(Schedule.window_start_time_s, Schedule.id_schedule)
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


def schedules_colgados(session: Session) -> list[str]:
    """Los que quedaron en RUNNING. Sólo tiene sentido al arrancar: con un
    worker único, todavía no hay nadie ejecutando nada.
    """
    filas = (
        session.query(Schedule.id_schedule, Schedule.service_s)
        .filter(Schedule.status_s == RUNNING)
        .order_by(Schedule.id_schedule)
        .all()
    )
    return [f"schedule:{f.id_schedule} — {f.service_s}" for f in filas]


def hay_schedules_en_error(session: Session) -> bool:
    """Si queda alguno en ERROR, la parada sigue vigente."""
    return (
        session.query(Schedule.id_schedule)
        .filter(Schedule.status_s == ERROR)
        .first()
    ) is not None


def proximo_schedule(session: Session, max_execution: timedelta):
    """El próximo a ejecutar, o None.

    La franja va de `window_start_time_s` hasta esa hora más `max_execution`;
    pasada, ya no arranca. Sin guarda diaria: con un reset por día, el estado
    alcanza.
    """
    limite = func.addtime(Schedule.window_start_time_s, _como_time(max_execution))
    return (
        session.query(Schedule)
        .join(SocialMedia, SocialMedia.id_sm == Schedule.id_sm)
        .filter(
            # La red retirada gana sobre el schedule habilitado. Son dos
            # decisiones de distinto nivel —"esta red no se recolecta más" contra
            # "este job está pausado"— y la de arriba no se puede dejar colgando
            # de que alguien se acuerde de pausar todos sus jobs.
            SocialMedia.enabled_sm.is_(True),
            Schedule.enabled_s.is_(True),
            Schedule.status_s == READY,
            func.curtime() >= Schedule.window_start_time_s,
            func.curtime() < limite,
        )
        .order_by(Schedule.window_start_time_s)
        .first()
    )

def solapamientos(session: Session,
                  max_execution: timedelta = MAX_EXECUTION_TIME) -> list[dict]:
    """Pares de schedules habilitados cuyas ventanas quedan demasiado juntas.

    Con un worker único, dos jobs nunca se pisan: el segundo espera a que
    termine el primero. Lo que pierde es franja — si el primero usa toda la
    suya, al segundo le queda exactamente el hueco entre las dos ventanas.
    Informa y no bloquea: es el peor caso, no la regla, y hay configuraciones
    ajustadas que son deliberadas.

    Comparar cada uno contra el anterior alcanza: los huecos se suman, así que
    un par no consecutivo demasiado cerca ya sale reportado por el consecutivo
    que tienen en el medio.
    """
    filas = (
        session.query(
            Schedule.id_schedule,
            SocialMedia.name_sm.label("red_social"),
            Schedule.service_s,
            Schedule.window_start_time_s,
        )
        .join(SocialMedia, SocialMedia.id_sm == Schedule.id_sm)
        .filter(Schedule.enabled_s.is_(True))
        .order_by(Schedule.window_start_time_s, Schedule.id_schedule)
        .all()
    )

    franja_min = int(max_execution.total_seconds()) // 60
    avisos = []
    for previo, actual in zip(filas, filas[1:]):
        hueco = _desde_medianoche(actual.window_start_time_s) - _desde_medianoche(previo.window_start_time_s)
        if hueco >= max_execution:
            continue
        hueco_min = int(hueco.total_seconds()) // 60
        avisos.append({
            "ids": [previo.id_schedule, actual.id_schedule],
            "hueco_min": hueco_min,
            "franja_min": franja_min,
            "mensaje": (
                f"«{actual.service_s}» ({actual.window_start_time_s.strftime('%H:%M')}) "
                f"abre a {hueco_min} min de «{previo.service_s}» "
                f"({previo.window_start_time_s.strftime('%H:%M')}). Con un solo "
                f"worker, si el primero usa toda su franja al segundo le quedan "
                f"esos {hueco_min} min en vez de {franja_min}."
            ),
        })
    return avisos


# --- Creación ---

def crear_schedule(
    session: Session,
    id_sm: int,
    service_s: str,
    enabled_s: bool = True,
    window_start_time_s=None,
    status_s: str | None = None,
):
    """
    Inserta un schedule nuevo para una red social. Una red puede tener varios.
    No hace commit: el llamador controla la transacción.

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

# --- Modificación ---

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


def detener_todo(session: Session) -> int:
    """Todos los schedules a ERROR: una recolección cortada pudo dejar marcas de
    actualización adelantadas, y eso no se detecta después.

    No toca `last_run_s`: la parada no es una corrida.
    """
    return (
        session.query(Schedule)
        .update({Schedule.status_s: ERROR}, synchronize_session=False)
    )


def reactivar_todos(session: Session) -> int:
    """Todos a READY. Los que ya vencieron su franja no arrancan igual."""
    return (
        session.query(Schedule)
        .update({Schedule.status_s: READY}, synchronize_session=False)
    )


def _como_time(delta: timedelta) -> str:
    """timedelta -> "HH:MM:SS", que es lo que entiende ADDTIME."""
    total = int(delta.total_seconds())
    return f"{total // 3600:02d}:{(total % 3600) // 60:02d}:{total % 60:02d}"


def _ultimo_borde(hora_reset: time):
    """El último cruce de la hora de reset: hoy si ya pasó, ayer si no."""
    h = hora_reset.strftime("%H:%M:%S")
    return case(
        (func.curtime() >= h, func.timestamp(func.curdate(), h)),
        else_=func.timestamp(func.date_sub(func.curdate(), text("INTERVAL 1 DAY")), h),
    )


def resetear_schedules(session: Session, hora_reset: time) -> int:
    """Devuelve a READY lo que cerró antes del último reset.

    ERROR queda afuera: es lo que persiste una parada. Idempotente.
    """
    return (
        session.query(Schedule)
        .filter(
            Schedule.status_s.in_((FINISHED, INTERRUPTED)),
            or_(
                Schedule.last_run_s.is_(None),
                Schedule.last_run_s < _ultimo_borde(hora_reset),
            ),
        )
        .update({Schedule.status_s: READY}, synchronize_session=False)
    )


def iniciar_schedule(session: Session, id_schedule: int) -> None:
    """RUNNING es además el lock: sin él una recolección larga se redispararía."""
    (
        session.query(Schedule)
        .filter(Schedule.id_schedule == id_schedule)
        .update({Schedule.status_s: RUNNING}, synchronize_session=False)
    )


def cerrar_schedule(session: Session, id_schedule: int, estado: str) -> None:
    """Cierra la corrida. `last_run_s` se sella acá y no al arrancar: es contra
    esa marca que el reset decide si el job ya cerró en el día en curso."""
    (
        session.query(Schedule)
        .filter(Schedule.id_schedule == id_schedule)
        .update({Schedule.status_s: estado, Schedule.last_run_s: func.now()},
                synchronize_session=False)
    )


# --- Borrado ---

def borrar_schedule(session: Session, id_schedule: int) -> None:
    """Baja de un schedule. No hace commit.

    Ninguna tabla lo referencia, así que no arrastra corpus. Los logs de sus
    corridas quedan en el volumen: la API los monta en sólo lectura y siguen
    siendo el historial de lo que pasó.

    RUNNING y ERROR lo impiden — el motivo de cada uno va en el mensaje de la
    excepción, no acá.
    """
    fila = session.get(Schedule, id_schedule)
    if fila is None:
        raise LookupError(f"No existe el schedule {id_schedule}")

    if fila.status_s == RUNNING:
        raise ValueError(
            f"El schedule {id_schedule} está corriendo ahora mismo. Borrarlo "
            f"dejaría la corrida sin dónde cerrar. Esperá a que termine."
        )

    if fila.status_s == ERROR:
        raise ValueError(
            f"El schedule {id_schedule} está en ERROR, que es lo que mantiene "
            f"detenido al orquestador hasta que alguien revise qué pasó. "
            f"Borrarlo levantaría la parada sin esa revisión: reactivalo "
            f"primero y después borralo."
        )

    session.delete(fila)
