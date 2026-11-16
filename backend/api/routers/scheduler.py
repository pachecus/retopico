"""Jobs de recolección: el calendario, la salud y los logs de cada corrida."""

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from lib import joblog
from lib.db_manager import crud

from dependencias import get_db
from schemas import ScheduleCreate, ScheduleUpdate

router = APIRouter()


def _avisos_de(db: Session, id_schedule: int) -> list[str]:
    """Los solapamientos que involucran a este schedule, ya commiteado.

    Se recalcula el cuadro entero y se filtra, en vez de comparar sólo la hora
    nueva contra las demás: así el estado de `enabled_s` sale de la fila y no
    hay que reproducir acá la regla de quién compite por el worker. Son menos de
    veinte filas.

    No bloquea la operación: dos ventanas juntas pueden ser deliberadas.
    """
    return [s["mensaje"] for s in crud.solapamientos(db)
            if id_schedule in s["ids"]]


@router.get("/scheduler/jobs")
def listar_jobs(db: Session = Depends(get_db)):
    """Lista todos los schedules con el nombre de su red social."""
    filas = crud.listar_schedules(db)
    return [row._asdict() for row in filas]


@router.get("/scheduler/solapamientos")
def listar_solapamientos(db: Session = Depends(get_db)):
    """Ventanas habilitadas demasiado juntas para un worker único.

    Endpoint propio y no parte de `/scheduler/salud`: ese sirve el último
    reporte que dejó el orquestador al pararse y da 404 mientras no hubo
    ninguna parada. Esto es un chequeo en vivo contra la base, y es lo único
    que cubre los schedules que ya estaban creados.
    """
    return crud.solapamientos(db)


@router.get("/scheduler/jobs/{id_schedule}")
def detalle_job(id_schedule: int, db: Session = Depends(get_db)):
    """Detalle de un schedule por su id."""
    fila = crud.obtener_schedule(db, id_schedule)
    if fila is None:
        raise HTTPException(status_code=404, detail=f"Schedule {id_schedule} no encontrado")
    return fila._asdict()


@router.post("/scheduler/jobs", status_code=201)
def crear_job(payload: ScheduleCreate, db: Session = Depends(get_db)):
    """Crea un schedule nuevo. Una red social puede tener varios."""
    try:
        nuevo = crud.crear_schedule(
            db,
            id_sm=payload.id_sm,
            service_s=payload.service_s,
            enabled_s=payload.enabled_s,
            window_start_time_s=payload.window_start_time_s,
        )
        db.commit()
        return {"id_schedule": nuevo.id_schedule,
                "mensaje": "Schedule creado correctamente",
                "advertencias": _avisos_de(db, nuevo.id_schedule)}
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(e))


@router.patch("/scheduler/jobs/{id_schedule}")
def actualizar_job(id_schedule: int, payload: ScheduleUpdate, db: Session = Depends(get_db)):
    """Actualiza parcialmente un schedule existente."""
    campos = {k: v for k, v in payload.model_dump().items() if v is not None}
    if not campos:
        raise HTTPException(status_code=400, detail="No se enviaron campos para actualizar")
    try:
        actualizado = crud.actualizar_schedule(db, id_schedule, **campos)
        if actualizado is None:
            raise HTTPException(status_code=404, detail=f"Schedule {id_schedule} no encontrado")
        db.commit()
        return {"id_schedule": actualizado.id_schedule,
                "mensaje": "Schedule actualizado correctamente",
                "advertencias": _avisos_de(db, actualizado.id_schedule)}
    except HTTPException:
        raise
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(e))


@router.delete("/scheduler/jobs/{id_schedule}")
def borrar_job(id_schedule: int, db: Session = Depends(get_db)):
    """Saca un schedule. Sus corridas quedan en el volumen de logs.

    409 y no 400 en los estados que lo impiden: no es un payload mal armado,
    es el estado actual del sistema el que no lo permite. Mismo criterio que
    `DELETE /collection/foros/{id_f}`.
    """
    try:
        crud.borrar_schedule(db, id_schedule)
        db.commit()
        return {"mensaje": "Schedule eliminado"}
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except ValueError as e:
        db.rollback()
        raise HTTPException(status_code=409, detail=str(e))
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(e))


@router.get("/scheduler/salud")
def diagnostico_de_salud():
    """El último reporte de salud, o 404 si nunca hubo una parada.

    Lo escribe el orquestador; acá sólo se sirve el archivo. Calcularlo tarda un
    minuto y no puede estar en una request.
    """
    reporte = joblog.ultimo_diagnostico()
    if reporte is None:
        raise HTTPException(status_code=404, detail="No hay reportes de salud")
    return reporte


@router.post("/scheduler/reactivar")
def reactivar_schedules(db: Session = Depends(get_db)):
    """Levanta el sistema después de una parada: todos los schedules a READY.

    Endpoint propio y no un campo del PATCH porque es una acción.
    """
    try:
        cantidad = crud.reactivar_todos(db)
        db.commit()
        return {"reactivados": cantidad, "mensaje": "Schedules reactivados"}
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(e))


@router.get("/scheduler/logs/huerfanos")
def listar_logs_huerfanos(db: Session = Depends(get_db)):
    """Corridas cuyo schedule ya no existe, agrupadas por el id que tenían.

    Borrar un schedule no borra su historial: los logs son archivos y la API
    los monta en sólo lectura. Sin esto quedarían sin camino desde la
    pantalla, aunque `/scheduler/jobs/{id}/logs` los siga sirviendo.
    """
    vivos = {fila.id_schedule for fila in crud.listar_schedules(db)}

    huerfanas: dict[int, list[str]] = {}
    for nombre in joblog.listar_logs("collection"):
        id_schedule = joblog.id_de_schedule(nombre)
        if id_schedule is None or id_schedule in vivos:
            continue
        huerfanas.setdefault(id_schedule, []).append(nombre)

    return [{"id_schedule": id_s, "corridas": corridas}
            for id_s, corridas in sorted(huerfanas.items())]


@router.get("/scheduler/jobs/{id_schedule}/logs")
def listar_logs_de_job(id_schedule: int):
    """Corridas de un schedule, de la más reciente a la más vieja.

    No consulta la base: los logs son archivos en el volumen compartido.
    """
    return joblog.listar_logs("collection", prefijo=joblog.prefijo_schedule(id_schedule))


@router.get("/scheduler/jobs/{id_schedule}/logs/{nombre}")
def leer_log_de_job(id_schedule: int, nombre: str):
    """Las líneas de una corrida puntual de un schedule."""
    esperado = joblog.prefijo_schedule(id_schedule)
    if not nombre.startswith(esperado):
        raise HTTPException(
            status_code=404,
            detail=f"La corrida '{nombre}' no pertenece al schedule {id_schedule}",
        )
    try:
        return {"nombre": nombre, "lineas": joblog.leer_log("collection", nombre)}
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail=f"No hay log para la corrida '{nombre}'")
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
