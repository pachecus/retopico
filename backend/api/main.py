"""
API REST pública. Es lo único que el frontend consume.

Usa `db_manager` como librería (importada en este mismo proceso), no como
servicio: no hay HTTP entre la API y la base.

Por ahora solo lo mínimo para que la cadena funcione de punta a punta. Los
endpoints con estadísticas se suman cuando el frontend los necesite.
"""

from contextlib import asynccontextmanager
from datetime import time, date
from typing import Any, Literal, Optional

from fastapi import FastAPI, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session
from sqlalchemy import text

from lib.db_manager.database import get_session, check_connection, engine
from lib.db_manager import crud
from lib import joblog


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Falla rápido si la base no está accesible, en vez de arrancar y contestar
    500 en cada request."""
    check_connection()
    yield


app = FastAPI(title="uy-social-topic-modeling API", version="0.1.0", lifespan=lifespan)


def get_db():
    session = next(get_session())
    try:
        yield session
    finally:
        session.close()

# ── Schemas Pydantic ──────────────────────────────────────────────────────────
# Payloads de entrada.

class ScheduleCreate(BaseModel):
    """Payload para crear un schedule nuevo."""
    id_sm: int
    service_s: str
    window_start_time_s: time
    enabled_s: bool = True



class AnioUpdate(BaseModel):
    """Payload para avanzar la ventana del corpus."""
    anio: int = Field(ge=2000, le=2100)


class ForoUpdate(BaseModel):
    """Payload para corregir el identificador con el que se consulta la fuente."""
    external_id_f: str


class ForoCreate(BaseModel):
    """Payload para agregar un canal, subreddit o foro.

    `external_id_f` es con qué se le pregunta a la fuente —un handle, un nombre
    de subreddit, un id de foro—, no cómo se muestra. El nombre visible lo
    escribe el scraper cuando lo resuelve por primera vez.
    """
    id_sm: int
    external_id_f: str
    name_f: Optional[str] = None


class ScheduleUpdate(BaseModel):
    """Payload para actualizar un schedule existente (todos los campos opcionales).

    `status_s` solo acepta READY: los otros cuatro estados son resultados de una
    ejecucion y los escribe el orquestador. Un cliente poniendo RUNNING deja el job
    trabado hasta el proximo arranque del orquestador, que es el unico que saca de
    ese estado.
    """
    service_s: Optional[str] = None
    enabled_s: Optional[bool] = None
    window_start_time_s: Optional[time] = None
    status_s: Optional[Literal["READY"]] = None


class SnapshotCreate(BaseModel):
    """El límite y la cantidad no se piden: los resuelve la base."""
    name_ss: str
    desc_ss: Optional[str] = None


class ModeloCreate(BaseModel):
    """Payload para dar de alta un nuevo modelo base."""
    name_mdl: str
    desc_mdl: Optional[str] = None
    params_mdl: dict
    trainable_mdl: bool = True
    
    
class ModeloUpdate(BaseModel):
    """Payload para actualizar un modelo base existente."""
    name_mdl: Optional[str] = None
    desc_mdl: Optional[str] = None
    params_mdl: Optional[dict] = None
    trainable_mdl: Optional[bool] = None


class ModelInstanceCreate(BaseModel):
    """Payload para crear una instancia de modelo."""
    id_mdl: int
    name_mi: str
    params_mi: Optional[dict] = None
    
class ModelInstanceUpdate(BaseModel):
    """Payload para actualizar una instancia de modelo existente."""
    name_mi: Optional[str] = None
    params_mi: Optional[dict] = None



class RunCreate(BaseModel):
    """`status_r` no se acepta: una corrida nueva siempre nace en READY."""
    id_pp: int
    id_mi: Optional[int] = None
    id_ss: Optional[int] = None
    id_u: Optional[int] = None
    desc_r: Optional[str] = None
    params_r: Optional[dict[str, Any]] = None


def _run_a_dict(run) -> dict:
    """Una corrida como la ve el frontend: ids para los combos, nombres para
    mostrar. Un `id_pp: 1` no le dice nada a nadie."""
    mi = run.model_instance_1  # None si es un run de solo preprocesamiento
    return {
        "id_r": run.id_r,
        "id_pp": run.id_pp,
        "id_mi": run.id_mi,
        "id_ss": run.id_ss,
        "id_u": run.id_u,
        "pipeline": run.preprocessing_pipeline_1.name_pp if run.preprocessing_pipeline_1 else None,
        # Nombre del modelo base, accedido a través de la instancia
        "modelo": mi.model_1.name_mdl if mi and mi.model_1 else None,
        "instancia": mi.name_mi if mi else None,
        "snapshot": run.snapshot_1.name_ss if run.snapshot_1 else None,
        "usuario": run.user_1.name_u if run.user_1 else None,
        "date_r": run.date_r,
        "desc_r": run.desc_r,
        "topic_qtty_r": run.topic_qtty_r,
        "params_r": run.params_r,
        "status_r": run.status_r,
        "is_training_r": run.is_training_r,
        # Implícito: sin instancia, es sólo preprocesamiento.
        "tipo": "preprocesamiento" if run.id_mi is None else "modelo",
    }


class ModuloPreprocesamientoCreate(BaseModel):
    """Payload para dar de alta un módulo nuevo en el catálogo."""
    name_p: str
    version_p: str
    desc_p: Optional[str] = None
    params_p: Optional[dict] = None
    date_p: Optional[date] = None


class ModuloPreprocesamientoUpdate(BaseModel):
    """Payload para editar un módulo existente (todos los campos opcionales).
    `date_p` no se puede editar: es fija."""
    name_p: Optional[str] = None
    version_p: Optional[str] = None
    desc_p: Optional[str] = None
    params_p: Optional[dict] = None


class PipelineCreate(BaseModel):
    """Payload para crear un pipeline nuevo (sin pasos todavía)."""
    name_pp: str
    desc_pp: Optional[str] = None


class PipelineUpdate(BaseModel):
    """Payload para editar name_pp / desc_pp de un pipeline existente."""
    name_pp: Optional[str] = None
    desc_pp: Optional[str] = None


class SecuenciaPipeline(BaseModel):
    """Lista ordenada de id_p que define la secuencia completa de un pipeline.
    Reemplaza la secuencia anterior entera: sirve tanto para armar un pipeline
    nuevo como para agregar, quitar o reordenar pasos de uno existente."""
    secuencia: list[int]


# ── Endpoints generales ───────────────────────────────────────────────────────

@app.get("/health")
def health():
    """
    Estado del servicio. Además del propio proceso, intenta una conexión real
    a la base (SELECT 1) para que se note enseguida si el problema es la base
    y no la app en sí.
    """
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        return {"status": "ok", "database": "connected"}
    except Exception as e:
        return {"status": "degraded", "database": "disconnected", "error": str(e)}


@app.get("/resumen")
def resumen(db: Session = Depends(get_db)):
    """Totales por tabla."""
    return crud.contar_registros(db)


@app.get("/social-media")
def listar_social_media(db: Session = Depends(get_db)):
    """
    Catálogo de redes sociales, usado por el frontend para armar el
    combobox de selección al crear un schedule (id_sm + name_sm).
    """
    filas = crud.listar_social_media(db)
    return [{"id_sm": f.id_sm, "name_sm": f.name_sm} for f in filas]



# ── Endpoints de Modelos ──────────────────────────────────────────────────────

@app.get("/models")
def listar_modelos(db: Session = Depends(get_db)):
    """Catálogo de modelos, con su schema y metadatos."""
    return [
        {
            "id_mdl": m.id_mdl,
            "name_mdl": m.name_mdl,
            "desc_mdl": m.desc_mdl,
            "params_mdl": m.params_mdl,
            "trainable_mdl": m.trainable_mdl
        }
        for m in crud.listar_modelos(db)
    ]


@app.post("/models", status_code=201)
def crear_modelo(payload: ModeloCreate, db: Session = Depends(get_db)):
    """Da de alta un modelo base en el catálogo."""
    try:
        nuevo = crud.crear_modelo(
            db,
            name_mdl=payload.name_mdl,
            desc_mdl=payload.desc_mdl,
            params_mdl=payload.params_mdl,
            trainable_mdl=payload.trainable_mdl,
        )
        db.commit()
        return {"id_mdl": nuevo.id_mdl, "mensaje": "Modelo creado correctamente"}
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(e))


@app.patch("/models/{id_mdl}")
def actualizar_modelo(id_mdl: int, payload: ModeloUpdate, db: Session = Depends(get_db)):
    """Actualiza un modelo base existente."""
    try:
        modelo = crud.actualizar_modelo(db, id_mdl, **payload.dict(exclude_unset=True))
        if modelo is None:
            raise HTTPException(status_code=404, detail="Modelo no encontrado")
        db.commit()
        return {"id_mdl": modelo.id_mdl, "mensaje": "Modelo actualizado correctamente"}
    except HTTPException:
        db.rollback()
        raise
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(e))


@app.delete("/models/{id_mdl}")
def eliminar_modelo(id_mdl: int, db: Session = Depends(get_db)):
    """Borra un modelo base (siempre que no tenga instancias asociadas)."""
    try:
        modelo = crud.eliminar_modelo(db, id_mdl)
        if modelo is None:
            raise HTTPException(status_code=404, detail="Modelo no encontrado")
        db.commit()
        return {"id_mdl": id_mdl, "mensaje": "Modelo eliminado correctamente"}
    except ValueError as e:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(e))
    except HTTPException:
        db.rollback()
        raise
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(e))


# ── Endpoints de Instancias de Modelos ────────────────────────────────────────

@app.get("/model-instances")
def listar_model_instances(db: Session = Depends(get_db)):
    """Lista todas las instancias de modelos con sus metadatos, modelo base y estado de entrenamiento."""
    instancias = crud.listar_model_instances(db)
    return [
        {
            "id_mi": i.id_mi,
            "name_mi": i.name_mi,
            "params_mi": i.params_mi,
            "id_mdl": i.id_mdl,
            "name_mdl": i.model_1.name_mdl,
            "desc_mdl": i.model_1.desc_mdl,
            "trainable_mdl": i.model_1.trainable_mdl,
            "params_mdl": i.model_1.params_mdl,
            "has_training_run": bool(i.training_run_1),
        }
        for i in instancias
    ]

@app.post("/model-instances", status_code=201)
def crear_model_instance(payload: ModelInstanceCreate, db: Session = Depends(get_db)):
    """Crea una instancia de un modelo con sus parámetros."""
    try:
        nuevo = crud.crear_model_instance(
            db,
            id_mdl=payload.id_mdl,
            name_mi=payload.name_mi,
            params_mi=payload.params_mi,
        )
        db.commit()
        return {"id_mi": nuevo.id_mi, "mensaje": "Instancia creada correctamente"}
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(e))

@app.patch("/model-instances/{id_mi}")
def modificar_model_instance(id_mi: int, payload: ModelInstanceUpdate, db: Session = Depends(get_db)):
    """Actualiza una instancia de modelo existente."""
    try:
        actualizado = crud.modificar_model_instance(
            db,
            id_mi=id_mi,
            name_mi=payload.name_mi,
            params_mi=payload.params_mi,
        )
        if not actualizado:
            raise HTTPException(status_code=404, detail="Instancia no encontrada")
        db.commit()
        return {"mensaje": "Instancia actualizada correctamente"}
    except HTTPException:
        db.rollback()
        raise
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(e))

@app.delete("/model-instances/{id_mi}")
def borrar_model_instance(id_mi: int, db: Session = Depends(get_db)):
    """Borra una instancia si no está en uso."""
    try:
        borrado = crud.borrar_model_instance(db, id_mi)
        if not borrado:
            raise HTTPException(status_code=404, detail="Instancia no encontrada")
        db.commit()
        return {"mensaje": "Instancia eliminada correctamente"}
    except ValueError as e:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(e))
    except HTTPException:
        db.rollback()
        raise
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(e))


# ── Endpoints de Mensajes ──────────────────────────────────────────────────────

@app.get("/mensajes/conteo")
def contar_mensajes(
    fecha_inicio: Optional[date] = None,
    fecha_fin: Optional[date] = None,
    id_sm: Optional[int] = None,
    id_ss: Optional[int] = None,
    db: Session = Depends(get_db),
):
    """
    Cantidad de mensajes que cumplen el filtro de fecha y/o red social.
    Pensado para que el frontend muestre "hay N mensajes disponibles" antes
    de que el usuario dispare el muestreo, así puede ajustar el rango o la
    cantidad con esa información a la vista.
    """
    if fecha_inicio and fecha_fin and fecha_inicio > fecha_fin:
        raise HTTPException(status_code=400, detail="fecha_inicio no puede ser posterior a fecha_fin")
    total = crud.contar_mensajes_filtrados(db, fecha_inicio, fecha_fin, id_sm, id_ss)
    return {"cantidad": total}


@app.get("/mensajes/muestreo")
def muestreo_mensajes(
    fecha_inicio: Optional[date] = None,
    fecha_fin: Optional[date] = None,
    id_sm: Optional[int] = None,
    cantidad: int = 50,
    db: Session = Depends(get_db),
):
    """
    Muestra aleatoria de mensajes filtrada por rango de fechas y/o red social.
    `cantidad` acotada a [1, 500] para no castigar la base con muestreos gigantes.
    """
    if cantidad < 1 or cantidad > 500:
        raise HTTPException(status_code=400, detail="cantidad debe estar entre 1 y 500")
    if fecha_inicio and fecha_fin and fecha_inicio > fecha_fin:
        raise HTTPException(status_code=400, detail="fecha_inicio no puede ser posterior a fecha_fin")
    filas = crud.muestrear_mensajes(db, fecha_inicio, fecha_fin, id_sm, cantidad)
    return [row._asdict() for row in filas]


@app.get("/mensajes/estadisticas/por-anio")
def estadisticas_mensajes_por_anio(
    id_sm: Optional[int] = None,
    fecha_inicio: Optional[date] = None,
    fecha_fin: Optional[date] = None,
    db: Session = Depends(get_db),
):
    """Cantidad de mensajes por año, opcionalmente filtrado por red social y/o franja de fechas."""
    if fecha_inicio and fecha_fin and fecha_inicio > fecha_fin:
        raise HTTPException(status_code=400, detail="fecha_inicio no puede ser posterior a fecha_fin")
    filas = crud.estadisticas_mensajes_por_anio(db, id_sm, fecha_inicio, fecha_fin)
    return [{"anio": int(row.anio), "cantidad": row.cantidad} for row in filas]


@app.get("/mensajes/estadisticas/por-red-social")
def estadisticas_mensajes_por_red_social(
    fecha_inicio: Optional[date] = None,
    fecha_fin: Optional[date] = None,
    db: Session = Depends(get_db),
):
    """Cantidad de mensajes por red social, opcionalmente acotada a una franja de fechas."""
    if fecha_inicio and fecha_fin and fecha_inicio > fecha_fin:
        raise HTTPException(status_code=400, detail="fecha_inicio no puede ser posterior a fecha_fin")
    filas = crud.estadisticas_mensajes_por_red_social(db, fecha_inicio, fecha_fin)
    return [row._asdict() for row in filas]


@app.get("/mensajes/estadisticas/por-foro")
def estadisticas_mensajes_por_foro(
    id_sm: int,
    fecha_inicio: Optional[date] = None,
    fecha_fin: Optional[date] = None,
    db: Session = Depends(get_db),
):
    """
    Cantidad de mensajes por foro dentro de una red social puntual,
    opcionalmente acotada a una franja de fechas. Es el "nivel de abajo" del
    gráfico de torta por red social: al elegir una red social específica,
    el frontend usa este endpoint para mostrar cómo se reparten sus
    mensajes entre sus distintos foros.
    """
    if fecha_inicio and fecha_fin and fecha_inicio > fecha_fin:
        raise HTTPException(status_code=400, detail="fecha_inicio no puede ser posterior a fecha_fin")
    filas = crud.estadisticas_mensajes_por_foro(db, id_sm, fecha_inicio, fecha_fin)
    return [row._asdict() for row in filas]


# ── Endpoints de Schedule ─────────────────────────────────────────────────────

@app.get("/scheduler/jobs")
def listar_jobs(db: Session = Depends(get_db)):
    """Lista todos los schedules con el nombre de su red social."""
    filas = crud.listar_schedules(db)
    return [row._asdict() for row in filas]


@app.get("/scheduler/jobs/{id_schedule}")
def detalle_job(id_schedule: int, db: Session = Depends(get_db)):
    """Detalle de un schedule por su id."""
    fila = crud.obtener_schedule(db, id_schedule)
    if fila is None:
        raise HTTPException(status_code=404, detail=f"Schedule {id_schedule} no encontrado")
    return fila._asdict()


@app.post("/scheduler/jobs", status_code=201)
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
        return {"id_schedule": nuevo.id_schedule, "mensaje": "Schedule creado correctamente"}
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(e))


@app.patch("/scheduler/jobs/{id_schedule}")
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
        return {"id_schedule": actualizado.id_schedule, "mensaje": "Schedule actualizado correctamente"}
    except HTTPException:
        raise
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(e))


# ── Endpoints de Preprocesamiento ─────────────────────────────────────────────

@app.get("/preprocessing/modules")
def listar_modulos_preprocesamiento(db: Session = Depends(get_db)):
    """
    Catálogo de módulos de preprocesamiento (name_p, version_p, desc_p,
    date_p), con la cantidad de pipelines donde aparece cada uno.
    """
    filas = crud.listar_modulos_preprocesamiento(db)
    return [
        {
            "id_p": f.id_p,
            "name_p": f.name_p,
            "version_p": f.version_p,
            "desc_p": f.desc_p,
            "date_p": f.date_p,
            "pipelines_count": f.pipelines_count,
        }
        for f in filas
    ]


@app.get("/preprocessing/modules/{id_p}")
def detalle_modulo_preprocesamiento(id_p: int, db: Session = Depends(get_db)):
    """Detalle de un módulo puntual, incluyendo `params_p` (JSON) completo."""
    modulo = crud.obtener_modulo_preprocesamiento(db, id_p)
    if modulo is None:
        raise HTTPException(status_code=404, detail=f"Módulo {id_p} no encontrado")
    return {
        "id_p": modulo.id_p,
        "name_p": modulo.name_p,
        "version_p": modulo.version_p,
        "desc_p": modulo.desc_p,
        "date_p": modulo.date_p,
        "params_p": modulo.params_p,
    }


@app.get("/preprocessing/pipelines")
def listar_pipelines(db: Session = Depends(get_db)):
    """Lista de pipelines (name_pp, desc_pp) con la cantidad de pasos que tiene cada uno."""
    filas = crud.listar_pipelines(db)
    return [
        {
            "id_pp": f.id_pp,
            "name_pp": f.name_pp,
            "desc_pp": f.desc_pp,
            "steps_count": f.steps_count,
        }
        for f in filas
    ]


@app.get("/preprocessing/pipelines/{id_pp}")
def detalle_pipeline(id_pp: int, db: Session = Depends(get_db)):
    """
    Detalle de un pipeline con sus pasos ordenados por `order_ps`, cada uno
    con el nombre, versión y parámetros del módulo que le corresponde.
    """
    resultado = crud.obtener_pipeline_con_pasos(db, id_pp)
    if resultado is None:
        raise HTTPException(status_code=404, detail=f"Pipeline {id_pp} no encontrado")
    pipeline, pasos = resultado
    return {
        "id_pp": pipeline.id_pp,
        "name_pp": pipeline.name_pp,
        "desc_pp": pipeline.desc_pp,
        "pasos": [
            {
                "order_ps": p.order_ps,
                "id_p": p.id_p,
                "name_p": p.name_p,
                "version_p": p.version_p,
                "params_p": p.params_p,
            }
            for p in pasos
        ],
    }


# ── Endpoints de Preprocesamiento — escritura ─────────────────────────────────

@app.post("/preprocessing/modules", status_code=201)
def crear_modulo(payload: ModuloPreprocesamientoCreate, db: Session = Depends(get_db)):
    """Da de alta un módulo nuevo en el catálogo de preprocesamiento."""
    try:
        nuevo = crud.crear_modulo_preprocesamiento(
            db,
            name_p=payload.name_p,
            version_p=payload.version_p,
            desc_p=payload.desc_p,
            params_p=payload.params_p,
            date_p=payload.date_p,
        )
        db.commit()
        return {"id_p": nuevo.id_p, "mensaje": "Módulo creado correctamente"}
    except Exception as e:
            db.rollback()
            raise HTTPException(status_code=400, detail=str(e))

    
@app.get("/scheduler/salud")
def diagnostico_de_salud():
    """El último reporte de salud, o 404 si nunca hubo una parada.

    Lo escribe el orquestador; acá sólo se sirve el archivo. Calcularlo tarda un
    minuto y no puede estar en una request.
    """
    reporte = joblog.ultimo_diagnostico()
    if reporte is None:
        raise HTTPException(status_code=404, detail="No hay reportes de salud")
    return reporte


@app.post("/scheduler/reactivar")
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


@app.get("/scheduler/jobs/{id_schedule}/logs")
def listar_logs_de_job(id_schedule: int):
    """Corridas de un schedule, de la más reciente a la más vieja.

    No consulta la base: los logs son archivos en el volumen compartido.
    """
    return joblog.listar_logs("scraping", prefijo=joblog.prefijo_schedule(id_schedule))


@app.get("/scheduler/jobs/{id_schedule}/logs/{nombre}")
def leer_log_de_job(id_schedule: int, nombre: str):
    """Las líneas de una corrida puntual de un schedule."""
    esperado = joblog.prefijo_schedule(id_schedule)
    if not nombre.startswith(esperado):
        raise HTTPException(
            status_code=404,
            detail=f"La corrida '{nombre}' no pertenece al schedule {id_schedule}",
        )
    try:
        return {"nombre": nombre, "lineas": joblog.leer_log("scraping", nombre)}
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail=f"No hay log para la corrida '{nombre}'")
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


# ── Endpoints de Snapshot ─────────────────────────────────────────────────────


# ── Configuración del corpus ─────────────────────────────────────────────────

@app.get("/scraping/config")
def config_de_scraping(db: Session = Depends(get_db)):
    """La ventana vigente del corpus y cuándo se movió por última vez."""
    cfg = crud.config_de_scraping(db)
    inicio, fin = cfg["ventana"]
    return {
        "anio": cfg["anio"],
        "anio_inicio": cfg["anio_inicio"],
        "ventana_utc": {"desde": inicio, "hasta": fin},
        "cambiada_en": cfg["cambiada_en"],
        "cobertura": crud.cobertura_de_la_ventana(db),
    }


@app.put("/scraping/config/anio")
def avanzar_ventana(payload: AnioUpdate, db: Session = Depends(get_db)):
    """Avanza la ventana al año siguiente.

    Endpoint propio y no un PATCH genérico porque **son dos escrituras que tienen
    que ir juntas**: el año y la marca que invalida las pasadas hechas sobre el
    año anterior. Separadas, avanzar no recolectaría nada nuevo y no habría forma
    de darse cuenta.
    """
    try:
        r = crud.avanzar_ventana(db, payload.anio)
        db.commit()
    except ValueError as e:
        db.rollback()
        raise HTTPException(status_code=409, detail=str(e))
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(e))

    if not r["cambio"]:
        return {"anio": r["anio"], "mensaje": "La ventana ya estaba en ese año"}
    return {
        "anio": r["anio"],
        "mensaje": (f"Ventana movida de {r['desde']} a {r['anio']}. Todas las "
                    f"marcas de completitud quedaron invalidadas: la próxima "
                    f"corrida revisa el catálogo entero."),
    }


@app.get("/scraping/cobertura")
def cobertura(id_sm: Optional[int] = None, db: Session = Depends(get_db)):
    """Cuántos foros faltan para que el año en curso esté cubierto.

    En cero, el año cerró: es el momento de congelar un snapshot y avanzar al
    siguiente.
    """
    return crud.cobertura_de_la_ventana(db, id_sm)


# ── Foros: canales, subreddits, hilos ─────────────────────────────────

@app.get("/scraping/foros")
def foros_con_estado(id_sm: Optional[int] = None, db: Session = Depends(get_db)):
    """Lo que el scraper recorre, con su estado frente al año en curso."""
    return crud.foros_con_estado(db, id_sm)


@app.post("/scraping/foros", status_code=201)
def crear_foro(payload: ForoCreate, db: Session = Depends(get_db)):
    """Agrega un canal, subreddit o foro. Entra en la próxima corrida."""
    try:
        nuevo = crud.crear_foro(db, payload.id_sm, payload.external_id_f,
                                      payload.name_f)
        db.commit()
        return {"id_f": nuevo.id_f, "mensaje": "Foro agregado"}
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(e))


@app.patch("/scraping/foros/{id_f}")
def actualizar_foro(id_f: int, payload: ForoUpdate, db: Session = Depends(get_db)):
    """Corrige el identificador de un foro. Sin él, el scraper lo saltea."""
    try:
        crud.actualizar_identificador(db, id_f, payload.external_id_f.strip())
        db.commit()
        return {"mensaje": "Identificador actualizado"}
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(e))


@app.delete("/scraping/foros/{id_f}")
def borrar_foro(id_f: int, db: Session = Depends(get_db)):
    """Saca un foro. Sólo si todavía no bajó nada."""
    try:
        crud.borrar_foro(db, id_f)
        db.commit()
        return {"mensaje": "Foro eliminado"}
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except ValueError as e:
        db.rollback()
        raise HTTPException(status_code=409, detail=str(e))
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(e))

@app.get("/snapshots")
def listar_snapshots(db: Session = Depends(get_db)):
    """Cortes del corpus registrados, del más reciente al más viejo."""
    return crud.listar_snapshots(db)


@app.post("/snapshots", status_code=201)
def crear_snapshot(payload: SnapshotCreate, db: Session = Depends(get_db)):
    """Fija un corte del corpus. Tarda unos segundos: cuenta los mensajes."""
    try:
        nuevo = crud.crear_snapshot(db, name_ss=payload.name_ss, desc_ss=payload.desc_ss)
        db.commit()
        return {
            "id_ss": nuevo.id_ss,
            "max_id_m_ss": nuevo.max_id_m_ss,
            "msg_qtty_ss": nuevo.msg_qtty_ss,
            "mensaje": "Snapshot creado correctamente",
        }
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(e))


# ── Endpoints de Run ──────────────────────────────────────────────────────────

@app.get("/runs")
def listar_runs(db: Session = Depends(get_db)):
    """La cola de corridas, de la más nueva a la más vieja."""
    return [_run_a_dict(r) for r in crud.listar_runs(db)]


@app.get("/runs/{id_r}")
def detalle_run(id_r: int, db: Session = Depends(get_db)):
    """Detalle de una corrida por su id."""
    run = crud.obtener_run(db, id_r)
    if run is None:
        raise HTTPException(status_code=404, detail=f"Run {id_r} no encontrado")
    return _run_a_dict(run)


@app.post("/runs", status_code=201)
def crear_run(payload: RunCreate, db: Session = Depends(get_db)):
    """Encola una corrida. La API no espera a que termine."""
    try:
        nuevo = crud.crear_run(
            db,
            id_pp=payload.id_pp,
            id_mi=payload.id_mi,
            id_ss=payload.id_ss,
            id_u=payload.id_u,
            desc_r=payload.desc_r,
            params_r=payload.params_r,
        )
        db.commit()
        return {"id_r": nuevo.id_r, "mensaje": "Run encolado correctamente"}
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/runs/{id_r}/reintentar")
def reintentar_run(id_r: int, db: Session = Depends(get_db)):
    """Reencola un run que terminó en ERROR: lo vuelve a READY para que el
    orquestador lo retome en su próximo ciclo."""
    try:
        actualizado = crud.reintentar_run(db, id_r)
        if actualizado is None:
            raise HTTPException(status_code=404, detail=f"Run {id_r} no encontrado")
        db.commit()
        return {"id_r": actualizado.id_r, "mensaje": "Run reencolado correctamente"}
    except HTTPException:
        raise
    except ValueError as e:
        db.rollback()
        raise HTTPException(status_code=409, detail=str(e))
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(e))
    

@app.patch("/preprocessing/modules/{id_p}")
def actualizar_modulo(id_p: int, payload: ModuloPreprocesamientoUpdate, db: Session = Depends(get_db)):
    """Actualiza parcialmente un módulo existente del catálogo."""
    campos = {k: v for k, v in payload.model_dump().items() if v is not None}
    if not campos:
        raise HTTPException(status_code=400, detail="No se enviaron campos para actualizar")
    try:
        actualizado = crud.actualizar_modulo_preprocesamiento(db, id_p, **campos)
        if actualizado is None:
            raise HTTPException(status_code=404, detail=f"Módulo {id_p} no encontrado")
        db.commit()
        return {"id_p": actualizado.id_p, "mensaje": "Módulo actualizado correctamente"}
    except HTTPException:
        raise
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(e))


@app.delete("/preprocessing/modules/{id_p}")
def eliminar_modulo(id_p: int, db: Session = Depends(get_db)):
    """Borra un módulo del catálogo. Falla con 409 si está en uso en algún pipeline."""
    try:
        borrado = crud.eliminar_modulo_preprocesamiento(db, id_p)
        if borrado is None:
            raise HTTPException(status_code=404, detail=f"Módulo {id_p} no encontrado")
        db.commit()
        return {"mensaje": f"Módulo {id_p} eliminado correctamente"}
    except HTTPException:
        raise
    except ValueError as e:
        db.rollback()
        raise HTTPException(status_code=409, detail=str(e))
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/preprocessing/pipelines", status_code=201)
def crear_pipeline(payload: PipelineCreate, db: Session = Depends(get_db)):
    """Crea un pipeline nuevo, sin pasos. Los pasos se cargan aparte con
    PUT /preprocessing/pipelines/{id_pp}/sequence."""
    try:
        nuevo = crud.crear_pipeline(db, name_pp=payload.name_pp, desc_pp=payload.desc_pp)
        db.commit()
        return {"id_pp": nuevo.id_pp, "mensaje": "Pipeline creado correctamente"}
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(e))


@app.patch("/preprocessing/pipelines/{id_pp}")
def actualizar_pipeline(id_pp: int, payload: PipelineUpdate, db: Session = Depends(get_db)):
    """Actualiza name_pp / desc_pp de un pipeline existente (no toca la secuencia)."""
    campos = {k: v for k, v in payload.model_dump().items() if v is not None}
    if not campos:
        raise HTTPException(status_code=400, detail="No se enviaron campos para actualizar")
    try:
        actualizado = crud.actualizar_pipeline(db, id_pp, **campos)
        if actualizado is None:
            raise HTTPException(status_code=404, detail=f"Pipeline {id_pp} no encontrado")
        db.commit()
        return {"id_pp": actualizado.id_pp, "mensaje": "Pipeline actualizado correctamente"}
    except HTTPException:
        raise
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(e))


@app.delete("/preprocessing/pipelines/{id_pp}")
def eliminar_pipeline(id_pp: int, db: Session = Depends(get_db)):
    """Borra un pipeline y su secuencia. Falla con 409 si ya tiene mensajes
    procesados o runs asociados."""
    try:
        borrado = crud.eliminar_pipeline(db, id_pp)
        if borrado is None:
            raise HTTPException(status_code=404, detail=f"Pipeline {id_pp} no encontrado")
        db.commit()
        return {"mensaje": f"Pipeline {id_pp} eliminado correctamente"}
    except HTTPException:
        raise
    except ValueError as e:
        db.rollback()
        raise HTTPException(status_code=409, detail=str(e))
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(e))


@app.put("/preprocessing/pipelines/{id_pp}/sequence")
def reemplazar_secuencia(id_pp: int, payload: SecuenciaPipeline, db: Session = Depends(get_db)):
    """
    Reemplaza la secuencia completa de pasos de un pipeline por la lista
    ordenada de `id_p` recibida (el `order_ps` sale de la posición en la
    lista). Crear la secuencia inicial, agregar un paso, quitar uno o
    reordenarlos son todos casos de este mismo endpoint.
    """
    try:
        actualizado = crud.reemplazar_secuencia_pipeline(db, id_pp, payload.secuencia)
        if actualizado is None:
            raise HTTPException(status_code=404, detail=f"Pipeline {id_pp} no encontrado")
        db.commit()
        return {"id_pp": actualizado.id_pp, "mensaje": "Secuencia actualizada correctamente"}
    except HTTPException:
        raise
    except ValueError as e:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(e))


# ── Endpoints de Sandbox (comparador antes/después) ───────────────────────────

@app.get("/preprocessing/sandbox/conteo")
def contar_mensajes_procesados(
    id_pp: int,
    fecha_inicio: Optional[date] = None,
    fecha_fin: Optional[date] = None,
    id_sm: Optional[int] = None,
    db: Session = Depends(get_db),
):
    """Cantidad de mensajes ya procesados por el pipeline `id_pp`, según el filtro dado."""
    if fecha_inicio and fecha_fin and fecha_inicio > fecha_fin:
        raise HTTPException(status_code=400, detail="fecha_inicio no puede ser posterior a fecha_fin")
    total = crud.contar_mensajes_procesados(db, id_pp, fecha_inicio, fecha_fin, id_sm)
    return {"cantidad": total}


@app.get("/preprocessing/sandbox/muestreo")
def muestreo_comparacion_mensajes(
    id_pp: int,
    fecha_inicio: Optional[date] = None,
    fecha_fin: Optional[date] = None,
    id_sm: Optional[int] = None,
    cantidad: int = 10,
    db: Session = Depends(get_db),
):
    """
    Muestra aleatoria de mensajes ya procesados por el pipeline `id_pp`,
    con el texto original (`mensaje_original`) y el limpio (`mensaje_limpio`)
    lado a lado. Pensado para el split-screen del sandbox.
    """
    if cantidad < 1 or cantidad > 100:
        raise HTTPException(status_code=400, detail="cantidad debe estar entre 1 y 100")
    if fecha_inicio and fecha_fin and fecha_inicio > fecha_fin:
        raise HTTPException(status_code=400, detail="fecha_inicio no puede ser posterior a fecha_fin")
    filas = crud.muestrear_comparacion_mensajes(db, id_pp, fecha_inicio, fecha_fin, id_sm, cantidad)
    return [row._asdict() for row in filas]

@app.get("/runs/{id_r}/log")
def leer_log_de_run(id_r: int):
    """El log de una corrida. 404 mientras no arrancó: el archivo recién existe
    cuando el orquestador la levanta."""
    nombre = joblog.nombre_corrida_run(id_r)
    try:
        return {"nombre": nombre, "lineas": joblog.leer_log("processing", nombre)}
    except FileNotFoundError:
        raise HTTPException(
            status_code=404,
            detail=f"El run {id_r} todavía no tiene log: no empezó a ejecutarse",
        )
