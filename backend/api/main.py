"""
API REST pública. Es lo único que el frontend consume.

Usa `db_manager` como librería (importada en este mismo proceso), no como
servicio: no hay HTTP entre la API y la base.

Por ahora solo lo mínimo para que la cadena funcione de punta a punta. Los
endpoints con estadísticas se suman cuando el frontend los necesite.
"""

import csv
import io
import json
import os
import re
import shutil
import tempfile
import zipfile
from contextlib import asynccontextmanager
from datetime import time, date, datetime
from pathlib import Path
from typing import Any, Literal, Optional

import yaml
from fastapi import FastAPI, Depends, HTTPException, UploadFile, File, Query
from fastapi.responses import FileResponse, StreamingResponse, Response
from pydantic import BaseModel, Field, field_validator
from sqlalchemy.orm import Session
from sqlalchemy import text

import jsonschema

from lib.db_manager.database import get_session, check_connection, engine
from lib.db_manager import crud
from lib.db_manager.models import Model, ModelInstance
from lib import joblog, prompts_llm
from lib.resultado_modelo import (
    NOMBRE_ASIGNACIONES, NOMBRE_MANIFIESTO, NOMBRE_TOPICOS, ErrorDeSalida, leer_salida,
)
from evolucion import router as evolucion_router


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Falla rápido si la base no está accesible, en vez de arrancar y contestar
    500 en cada request."""
    check_connection()
    yield


app = FastAPI(title="uy-social-topic-modeling API", version="0.1.0", lifespan=lifespan)
app.include_router(evolucion_router)  # evolución de tópicos en el tiempo


def get_db():
    session = next(get_session())
    try:
        yield session
    finally:
        session.close()

# ── Schemas Pydantic ──────────────────────────────────────────────────────────
# Payloads de entrada.

def _ventana_o_error(hora: time | None) -> time | None:
    """Rechaza una ventana con la que el job no podría cumplir su franja.

    La regla vive en `crud` junto a la constante que la define; acá sólo se
    traduce a un error de payload. Es validación de esquema y no del endpoint
    para que valga igual al crear y al editar, sin tener que acordarse en cada
    uno.
    """
    motivo = crud.validar_ventana(hora)
    if motivo:
        raise ValueError(motivo)
    return hora


class ScheduleCreate(BaseModel):
    """Payload para crear un schedule nuevo."""
    id_sm: int
    service_s: str
    window_start_time_s: time
    enabled_s: bool = True

    @field_validator("window_start_time_s")
    @classmethod
    def _validar_ventana(cls, v: time) -> time:
        return _ventana_o_error(v)



class AnioUpdate(BaseModel):
    """Payload para mover la ventana del corpus.

    `forzar` no saca la guarda: la deja pasar a pedido. Sin él, el endpoint
    sigue aceptando únicamente el año siguiente, que es el movimiento normal y
    el que no necesita que nadie piense.
    """
    anio: int = Field(ge=2000, le=2100)
    forzar: bool = False


class ForoUpdate(BaseModel):
    """Payload para corregir el identificador con el que se consulta la fuente."""
    external_id_f: str


class ForoCreate(BaseModel):
    """Payload para agregar un canal, subreddit o foro.

    `external_id_f` es con qué se le pregunta a la fuente —un handle, un nombre
    de subreddit, un id de foro—, no cómo se muestra. El nombre visible lo
    escribe el recolector cuando lo resuelve por primera vez.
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

    @field_validator("window_start_time_s")
    @classmethod
    def _validar_ventana(cls, v: Optional[time]) -> Optional[time]:
        return _ventana_o_error(v)


class SocialMediaUpdate(BaseModel):
    """Payload para retirar una red de la recolección, o reactivarla."""
    enabled_sm: bool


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


class PromptCreate(BaseModel):
    """Payload para crear un prompt del modelo LLM. El id sale del nombre. `fases`
    no se tipa acá a propósito: la valida `lib.prompts_llm` contra el contrato de
    la estrategia, y devuelve todos los errores juntos y no solo el primero."""
    nombre: str
    estrategia: str
    descripcion: Optional[str] = None
    basado_en: Optional[str] = None
    fases: dict[str, Any]



class RunCreate(BaseModel):
    """`status_r` no se acepta: una corrida nueva nace en READY, o en
    INTERRUPTED con `for_cluster` para que el orquestador local no la tome."""
    id_pp: int
    id_mi: Optional[int] = None
    id_ss: Optional[int] = None
    id_u: Optional[int] = None
    desc_r: Optional[str] = None
    params_r: Optional[dict[str, Any]] = None
    is_training_r: bool = False
    for_cluster: bool = False


class EvaluationCreate(BaseModel):
    """`status_ev` no se acepta: una evaluación nueva siempre nace en READY.
    `force` recalcula una que ya terminó y pisa su resultado."""
    id_em: int
    force: bool = False


# La carpeta modelos/ del orquestador (ver docker-compose.yml).
MODELOS_DIR = Path(os.getenv("MODELOS_DIR", "/modelos"))


def _modelo_en_pc(id_mi: int) -> Optional[Path]:
    """El modelo entrenado de la instancia en esta PC: `modelo_{id_mi}.pkl`, o una
    carpeta en BERTopic y el ETM. Se prueban las dos porque esta imagen no tiene
    las dependencias de los modelos para preguntarle la extensión a la clase."""
    for ruta in (MODELOS_DIR / f"modelo_{id_mi}.pkl", MODELOS_DIR / f"modelo_{id_mi}"):
        if ruta.exists():
            return ruta
    return None


def _archivo_modelo_en_pc(id_mi: Optional[int]) -> Optional[str]:
    """Con qué nombre se baja (una carpeta va comprimida); None si no está."""
    ruta = _modelo_en_pc(id_mi) if id_mi is not None else None
    if ruta is None:
        return None
    return ruta.name if ruta.is_file() else f"{ruta.name}.zip"


def _entrenamiento_de_inferencia(run, mi) -> dict:
    """Qué corrida entrenó la instancia y si fue en el cluster; None si no es inferencia."""
    entrenamiento = mi.training_run_1 if mi is not None and not run.is_training_r else None
    return {
        "run_entrenamiento": entrenamiento.id_r if entrenamiento else None,
        "entrenamiento_en_cluster": crud.es_run_de_cluster(entrenamiento) if entrenamiento else None,
    }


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
        **_entrenamiento_de_inferencia(run, mi),
        "modelo_en_pc": _archivo_modelo_en_pc(run.id_mi),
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

    Incluye las retiradas, con `enabled_sm` en False. No se filtran acá porque
    esta misma lista arma los filtros de Mensajes y Pipelines, y los mensajes de
    una red retirada siguen siendo corpus: esconderlos ahí sería esconder datos.
    Cada pantalla decide qué hacer con la marca.
    """
    filas = crud.listar_social_media(db)
    return [{"id_sm": f.id_sm, "name_sm": f.name_sm,
             "enabled_sm": bool(f.enabled_sm)} for f in filas]


@app.patch("/social-media/{id_sm}")
def cambiar_estado_red(id_sm: int, payload: SocialMediaUpdate,
                       db: Session = Depends(get_db)):
    """Retira una red de la recolección, o la vuelve a poner.

    Retirarla no borra nada: sus foros, hilos y mensajes quedan, y se siguen
    consultando igual. Lo que cambia es que el orquestador deja de levantar sus
    jobs y que sus foros salen de la cuenta de cobertura — sin eso quedarían
    pendientes para siempre y el año no cerraría nunca.
    """
    try:
        fila = crud.cambiar_estado_social_media(db, id_sm, payload.enabled_sm)
        db.commit()
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(e))

    return {
        "id_sm": fila.id_sm,
        "name_sm": fila.name_sm,
        "enabled_sm": bool(fila.enabled_sm),
        "mensaje": (f"«{fila.name_sm}» vuelve a recolectarse."
                    if payload.enabled_sm else
                    f"«{fila.name_sm}» queda retirada: se deja de recolectar y "
                    f"sus foros salen de la cuenta de cobertura. Lo ya "
                    f"recolectado no se toca."),
    }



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
            "run_entrenamiento": i.training_run_1.id_r if i.training_run_1 else None,
            "entrenada_en_cluster": bool(i.training_run_1 and crud.es_run_de_cluster(i.training_run_1)),
            "modelo_en_pc": _archivo_modelo_en_pc(i.id_mi),
        }
        for i in instancias
    ]


@app.get("/model-instances/{id_mi}/modelo-entrenado")
def descargar_modelo_entrenado(id_mi: int, db: Session = Depends(get_db)):
    """El modelo entrenado de la instancia, para inferir con él en el cluster. La
    carpeta (BERTopic, ETM) va comprimida."""
    if db.get(ModelInstance, id_mi) is None:
        raise HTTPException(status_code=404, detail=f"Instancia {id_mi} no encontrada")
    ruta = _modelo_en_pc(id_mi)
    if ruta is None:
        raise HTTPException(
            status_code=404,
            detail=f"La instancia {id_mi} no tiene un modelo entrenado en esta PC.",
        )
    if ruta.is_file():
        return FileResponse(ruta, filename=ruta.name, media_type="application/octet-stream")

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as zf:
        for archivo in sorted(ruta.rglob("*")):
            if archivo.is_file():
                zf.write(archivo, f"{ruta.name}/{archivo.relative_to(ruta).as_posix()}")
    return Response(
        content=buffer.getvalue(),
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{ruta.name}.zip"'},
    )

@app.post("/model-instances", status_code=201)
def crear_model_instance(payload: ModelInstanceCreate, db: Session = Depends(get_db)):
    """Crea una instancia de un modelo con sus parámetros."""
    try:
        modelo = db.get(Model, payload.id_mdl)
        if not modelo:
            raise HTTPException(status_code=404, detail="Modelo base no encontrado")
            
        if payload.params_mi and modelo.params_mdl:
            try:
                jsonschema.validate(instance=payload.params_mi, schema=modelo.params_mdl)
            except jsonschema.exceptions.ValidationError as ve:
                raise HTTPException(status_code=400, detail=f"Error de validación en parámetros: {ve.message}")
        _validar_prompt_de_instancia(payload.params_mi)

        nuevo = crud.crear_model_instance(
            db,
            id_mdl=payload.id_mdl,
            name_mi=payload.name_mi,
            params_mi=payload.params_mi,
        )
        db.commit()
        return {"id_mi": nuevo.id_mi, "mensaje": "Instancia creada correctamente"}
    except HTTPException:
        db.rollback()
        raise
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(e))

@app.patch("/model-instances/{id_mi}")
def modificar_model_instance(id_mi: int, payload: ModelInstanceUpdate, db: Session = Depends(get_db)):
    """Actualiza una instancia de modelo existente."""
    try:
        if payload.params_mi is not None:
            instancia = db.get(ModelInstance, id_mi)
            if not instancia:
                raise HTTPException(status_code=404, detail="Instancia no encontrada")
                
            modelo = instancia.model_1
            if modelo and modelo.params_mdl:
                try:
                    jsonschema.validate(instance=payload.params_mi, schema=modelo.params_mdl)
                except jsonschema.exceptions.ValidationError as ve:
                    raise HTTPException(status_code=400, detail=f"Error de validación en parámetros: {ve.message}")
            _validar_prompt_de_instancia(payload.params_mi)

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


# ── Endpoints de Prompts del modelo LLM ────────────────────────────────────────
#
# Los prompts son archivos YAML en lib/prompts_llm/catalogo (fuera de git, ver su
# README), no filas de la base. Son inmutables: no hay PUT; "modificar" uno es
# crear otro con `basado_en`.

def _instancias_con_prompt(db: Session, id_prompt: str) -> list[str]:
    """Nombres de las instancias cuyo `params_mi.prompt` es este id."""
    return [
        i.name_mi for i in crud.listar_model_instances(db)
        if (i.params_mi or {}).get("prompt") == id_prompt
    ]


def _validar_prompt_de_instancia(params_mi: dict | None) -> None:
    """Una instancia que nombra un prompt tiene que nombrar uno que exista: si
    no, el run falla recién al arrancar. Solo el modelo LLM usa `prompt`."""
    id_prompt = (params_mi or {}).get("prompt")
    if not isinstance(id_prompt, str):
        return
    try:
        prompts_llm.leer(id_prompt)
    except prompts_llm.PromptNoEncontrado:
        raise HTTPException(
            status_code=400,
            detail=f"El prompt '{id_prompt}' no está en el catálogo. Crealo o importalo antes.",
        )
    except prompts_llm.PromptInvalido as e:
        raise HTTPException(
            status_code=400,
            detail=f"El archivo del prompt '{id_prompt}' no es válido: {'; '.join(e.errores)}",
        )


@app.get("/prompts")
def listar_prompts(db: Session = Depends(get_db)):
    """Los prompts del catálogo, sin el texto de las fases, con las instancias que
    usa cada uno. Un archivo roto aparece con `error` en vez de esconderse."""
    en_uso: dict[str, list[str]] = {}
    for i in crud.listar_model_instances(db):
        id_prompt = (i.params_mi or {}).get("prompt")
        if isinstance(id_prompt, str):
            en_uso.setdefault(id_prompt, []).append(i.name_mi)
    return [{**p, "instancias": en_uso.get(p["id"], [])} for p in prompts_llm.listar()]


@app.get("/prompts/{id_prompt}")
def obtener_prompt(id_prompt: str, db: Session = Depends(get_db)):
    """Un prompt completo, con sus tres fases."""
    try:
        prompt = prompts_llm.leer(id_prompt)
    except prompts_llm.PromptNoEncontrado as e:
        raise HTTPException(status_code=404, detail=str(e))
    except prompts_llm.PromptInvalido as e:
        raise HTTPException(status_code=409, detail=e.errores)
    return {**prompt, "instancias": _instancias_con_prompt(db, id_prompt)}


@app.post("/prompts", status_code=201)
def crear_prompt(payload: PromptCreate):
    """Crea un prompt nuevo, de cero o a partir de otro (`basado_en`). Nunca pisa uno
    existente: con un nombre repetido devuelve 409."""
    try:
        prompt = prompts_llm.crear(
            payload.nombre, payload.estrategia, payload.fases,
            descripcion=payload.descripcion or "", basado_en=payload.basado_en,
        )
    except prompts_llm.PromptInvalido as e:
        # Lista de motivos: el frontend los muestra todos juntos.
        raise HTTPException(status_code=422, detail=e.errores)
    except prompts_llm.PromptYaExiste as e:
        raise HTTPException(status_code=409, detail=str(e))
    except prompts_llm.PromptNoEncontrado as e:
        raise HTTPException(status_code=400, detail=f"'basado_en' no existe: {e}")
    return {"id": prompt["id"], "mensaje": "Prompt creado correctamente"}


@app.get("/prompt-variables")
def variables_de_prompt():
    """Las estrategias, con sus fases en orden y las variables que tiene que tener
    la consigna de cada una, más cómo se explica cada estrategia y cada fase.
    Viajan desde acá para que el frontend no repita la lista."""
    return {
        "estrategias": prompts_llm.ESTRATEGIAS,
        "explicaciones": prompts_llm.EXPLICACIONES,
        "fases": prompts_llm.FASES_INFO,
    }


@app.get("/prompts/{id_prompt}/yaml")
def bajar_prompt_yaml(id_prompt: str):
    """El archivo del prompt, para compartirlo por fuera del repo (Drive)."""
    try:
        prompt = prompts_llm.leer(id_prompt)
    except prompts_llm.PromptNoEncontrado as e:
        raise HTTPException(status_code=404, detail=str(e))
    except prompts_llm.PromptInvalido as e:
        raise HTTPException(status_code=409, detail=e.errores)
    return Response(
        content=prompts_llm.a_yaml(prompt),
        media_type="application/x-yaml",
        headers={"Content-Disposition": f'attachment; filename="{id_prompt}.yaml"'},
    )


@app.post("/prompts/importar", status_code=201)
async def importar_prompt(archivo: UploadFile = File(...)):
    """Crea un prompt a partir del `.yaml` bajado de otro catálogo. Mismos errores
    que `POST /prompts`; `basado_en` se descarta porque puede no estar acá."""
    try:
        texto = (await archivo.read()).decode("utf-8")
    except UnicodeDecodeError:
        raise HTTPException(status_code=400, detail="El archivo no es texto UTF-8: ¿es un .yaml?")
    try:
        prompt = prompts_llm.importar(texto)
    except prompts_llm.PromptInvalido as e:
        raise HTTPException(status_code=422, detail=e.errores)
    except prompts_llm.PromptYaExiste as e:
        raise HTTPException(status_code=409, detail=str(e))
    return {"id": prompt["id"], "mensaje": f"Prompt '{prompt['nombre']}' importado correctamente"}


@app.delete("/prompts/{id_prompt}")
def borrar_prompt(id_prompt: str, db: Session = Depends(get_db)):
    """Borra un prompt, solo si ninguna instancia lo usa: una instancia que apunta a
    un prompt borrado no se puede volver a entrenar."""
    instancias = _instancias_con_prompt(db, id_prompt)
    if instancias:
        raise HTTPException(
            status_code=409,
            detail=(
                f"No se puede borrar: lo usan las instancias {', '.join(instancias)}. "
                "Borralas o cambiales el prompt antes."
            ),
        )
    try:
        prompts_llm.borrar(id_prompt)
    except prompts_llm.PromptNoEncontrado as e:
        raise HTTPException(status_code=404, detail=str(e))
    return {"mensaje": "Prompt eliminado correctamente"}


# ── Endpoints de Mensajes ──────────────────────────────────────────────────────

def _validar_filtros_mensajes(fecha_inicio, fecha_fin, prob_min, prob_max):
    """Chequeos compartidos por todo lo que filtra mensajes.

    Un rango invertido no es "cero resultados", es un filtro mal armado: se
    contesta 400 para que el frontend muestre el error en vez de una tabla
    vacía que parece un corpus vacío.
    """
    if fecha_inicio and fecha_fin and fecha_inicio > fecha_fin:
        raise HTTPException(status_code=400, detail="fecha_inicio no puede ser posterior a fecha_fin")

    for nombre, valor in (("prob_min", prob_min), ("prob_max", prob_max)):
        if valor is not None and not 0.0 <= valor <= 1.0:
            raise HTTPException(status_code=400, detail=f"{nombre} debe estar entre 0.0 y 1.0")

    if prob_min is not None and prob_max is not None and prob_min > prob_max:
        raise HTTPException(status_code=400, detail="prob_min no puede ser mayor que prob_max")


def _validar_foros_de_run(db: Session, params: dict) -> None:
    """Rechaza un `params_r["foros"]` con el que el run no correría sobre lo
    que dice.

    Sin la clave no hay nada que validar: entran todos los foros. Con la clave,
    la lista vacía es un run sin mensajes, y un `id_f` que no existe es uno que
    arranca con menos fuentes de las elegidas sin que nada lo avise.
    """
    if "foros" not in params:
        return
    foros = params["foros"]
    # `bool` es subclase de `int`: sin excluirlo, `[true]` pasaría como el foro 1.
    if not isinstance(foros, list) or not all(
        isinstance(f, int) and not isinstance(f, bool) for f in foros
    ):
        raise HTTPException(status_code=400, detail="foros debe ser una lista de id_f")
    if not foros:
        raise HTTPException(
            status_code=400,
            detail="foros no puede estar vacío: el run no tendría mensajes. "
                   "Para incluir todos los foros, no mandar la clave.",
        )
    faltan = crud.foros_inexistentes(db, foros)
    if faltan:
        raise HTTPException(
            status_code=400,
            detail=f"No existen los foros con id_f {', '.join(map(str, faltan))}",
        )


@app.get("/mensajes/idiomas")
def listar_idiomas(db: Session = Depends(get_db)):
    """Códigos de idioma detectados en el corpus, para armar el filtro.

    Sólo los códigos: la cantidad por idioma la da
    `/mensajes/estadisticas/por-idioma`, y contar acá sería recorrer el índice
    entero cada vez que se abre un desplegable.
    """
    return {
        "idiomas": crud.listar_idiomas_detectados(db),
        # El valor con el que se pide "los que todavía no pasaron por la
        # detección". Viaja en la respuesta y no hardcodeado en el frontend
        # para que haya un solo lugar donde cambiarlo.
        "sin_detectar": crud.IDIOMA_SIN_DETECTAR,
    }


@app.get("/mensajes/conteo")
def contar_mensajes(
    fecha_inicio: Optional[date] = None,
    fecha_fin: Optional[date] = None,
    id_sm: Optional[int] = None,
    id_ss: Optional[int] = None,
    idiomas: Optional[list[str]] = Query(default=None),
    prob_min: Optional[float] = None,
    prob_max: Optional[float] = None,
    foros: Optional[list[int]] = Query(default=None),
    db: Session = Depends(get_db),
):
    """
    Cantidad de mensajes que cumplen el filtro de fecha y/o red social.
    Pensado para que el frontend muestre "hay N mensajes disponibles" antes
    de que el usuario dispare el muestreo, así puede ajustar el rango o la
    cantidad con esa información a la vista.

    Acepta exactamente los mismos filtros que `/mensajes/muestreo` —snapshot,
    idiomas, rango de probabilidad— porque su razón de ser es anticipar cuántos
    mensajes va a devolver ese muestreo. Si aceptara menos, el número mostrado
    sería el de otro universo.

    `foros` es el filtro de fuentes de un run (`id_f` incluidos), repetido para
    pedir varios (`?foros=3&foros=4`). Está acá y no en el muestreo porque este
    conteo también anticipa cuántos mensajes va a tener una tarea al encolarla.
    Sin el parámetro, todos los foros.
    """
    _validar_filtros_mensajes(fecha_inicio, fecha_fin, prob_min, prob_max)
    total = crud.contar_mensajes_filtrados(
        db, fecha_inicio, fecha_fin, id_sm, id_ss, idiomas, prob_min, prob_max,
        foros=foros,
    )
    return {"cantidad": total}


@app.get("/mensajes/muestreo")
def muestreo_mensajes(
    fecha_inicio: Optional[date] = None,
    fecha_fin: Optional[date] = None,
    id_sm: Optional[int] = None,
    id_ss: Optional[int] = None,
    cantidad: int = 50,
    idiomas: Optional[list[str]] = Query(default=None),
    prob_min: Optional[float] = None,
    prob_max: Optional[float] = None,
    db: Session = Depends(get_db),
):
    """
    Muestra aleatoria de mensajes filtrada por rango de fechas, red social,
    snapshot, idioma(s) detectado(s) y confianza de esa detección.
    `cantidad` acotada a [1, 500] para no castigar la base con muestreos gigantes.

    `idiomas` se repite para pedir varios (`?idiomas=es&idiomas=pt`). El valor
    especial que devuelve `/mensajes/idiomas` en `sin_detectar` trae los que
    todavía no pasaron por la detección.

    Ojo con combinar ese valor especial con `prob_min`/`prob_max`: un mensaje
    sin idioma tampoco tiene probabilidad, y una probabilidad NULL no entra en
    ningún rango, así que la combinación devuelve cero filas. Es correcto, pero
    conviene avisarlo en la UI.

    Cada fila incluye `idioma` y `probabilidad` aunque no se haya filtrado por
    ellos: es lo que permite leer la muestra y juzgar la detección sin ir a
    consultar mensaje por mensaje.
    """
    if cantidad < 1 or cantidad > 500:
        raise HTTPException(status_code=400, detail="cantidad debe estar entre 1 y 500")
    _validar_filtros_mensajes(fecha_inicio, fecha_fin, prob_min, prob_max)
    filas = crud.muestrear_mensajes(
        db, fecha_inicio, fecha_fin, id_sm, cantidad, id_ss, idiomas, prob_min, prob_max
    )
    return [row._asdict() for row in filas]


def _generar_csv_mensajes(
    fecha_inicio=None,
    fecha_fin=None,
    id_sm=None,
    id_ss=None,
    idiomas=None,
    prob_min=None,
    prob_max=None,
    foros=None,
):
    """
    Generador compartido por `/mensajes/exportar` y
    `/runs/{id_r}/exportar/csv`: arma el CSV del universo COMPLETO de
    mensajes que cumplen el filtro dado, en streaming.

    La Query se arma en `crud` sin materializar y se recorre con
    `.yield_per()`, escribiendo cada fila al vuelo. Así el proceso no
    necesita cargar en memoria un corpus que puede tener millones de filas
    antes de poder empezar a responder.

    Abre su propia sesión de DB (no usa `Depends(get_db)`, que la cerraría
    apenas termina la función que llama a este generador, antes de que
    Starlette empiece a consumirlo) y la cierra explícitamente al final.
    """
    session = next(get_session())
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    try:
        # Se resuelve una sola vez, no por mensaje: mucho más chico que
        # `messages`, así que evita el JOIN fila por fila (ver docstring
        # de `exportar_mensajes_filtrados`).
        contexto = crud.mapa_contexto_threads(session)

        writer.writerow(["id_m", "red_social", "foro", "thread", "fecha", "mensaje", "id_t"])
        yield buffer.getvalue()
        buffer.seek(0)
        buffer.truncate(0)

        query = crud.exportar_mensajes_filtrados(
            session, fecha_inicio, fecha_fin, id_sm, id_ss, idiomas, prob_min, prob_max,
            foros=foros,
        )
        # `stream_results=True` le pide al driver (pymysql) un cursor
        # server-side: sin esto, `.yield_per()` no sirve de mucho porque
        # el driver ya bajó el resultset completo a memoria antes de que
        # este loop arranque a iterar.
        query = query.execution_options(stream_results=True)

        filas_en_buffer = 0
        for fila in query.yield_per(2000):
            thread, foro, red_social = contexto.get(fila.id_t, ("", "", ""))
            writer.writerow([fila.id_m, red_social, foro, thread, fila.date_m, fila.message_m, fila.id_t])
            filas_en_buffer += 1
            # Se junta un lote de filas antes de flushear la respuesta:
            # emitir un chunk HTTP por fila desperdicia I/O de red.
            if filas_en_buffer >= 500:
                yield buffer.getvalue()
                buffer.seek(0)
                buffer.truncate(0)
                filas_en_buffer = 0

        if filas_en_buffer:
            yield buffer.getvalue()
    finally:
        session.close()


@app.get("/mensajes/exportar")
def exportar_mensajes(
    fecha_inicio: Optional[date] = None,
    fecha_fin: Optional[date] = None,
    id_sm: Optional[int] = None,
    id_ss: Optional[int] = None,
    idiomas: Optional[list[str]] = Query(default=None),
    prob_min: Optional[float] = None,
    prob_max: Optional[float] = None,
    db: Session = Depends(get_db),
):
    """
    Exporta a CSV el universo COMPLETO de mensajes que cumplen el filtro de
    fecha, red social, snapshot, idioma(s) y/o rango de confianza — sin el
    límite de cantidad que tiene `/mensajes/muestreo`. Ver
    `_generar_csv_mensajes` para el detalle del streaming.

    `idiomas` se repite para pedir varios (`?idiomas=es&idiomas=pt`), igual
    que en `/mensajes/muestreo` y `/mensajes/conteo`.
    """
    if fecha_inicio and fecha_fin and fecha_inicio > fecha_fin:
        raise HTTPException(status_code=400, detail="fecha_inicio no puede ser posterior a fecha_fin")
    _validar_filtros_mensajes(fecha_inicio, fecha_fin, prob_min, prob_max)

    nombre_archivo = "mensajes_exportados.csv"
    return StreamingResponse(
        _generar_csv_mensajes(fecha_inicio, fecha_fin, id_sm, id_ss, idiomas, prob_min, prob_max),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{nombre_archivo}"'},
    )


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


@app.get("/mensajes/estadisticas/distribucion-probabilidad")
def distribucion_probabilidad_idioma(
    id_sm: Optional[int] = None,
    fecha_inicio: Optional[date] = None,
    fecha_fin: Optional[date] = None,
    idiomas: Optional[list[str]] = Query(default=None),
    prob_min: Optional[float] = None,
    prob_max: Optional[float] = None,
    db: Session = Depends(get_db),
):
    """Cuántos mensajes hay en cada tramo de confianza de la detección.

    El promedio por idioma esconde la forma del reparto: 0,85 puede ser todo
    junto en 0,85 o mitad en 0,99 y mitad en 0,6, y esas dos situaciones piden
    umbrales distintos. Este endpoint devuelve el histograma para poder verlo.

    Cada fila trae:
    - `tramo`: el índice del bin que devuelve la base (0 = [0,0-0,1) … 9 =
      [0,9-1,0]; -1 = con idioma pero sin confianza guardada).
    - `desde` / `hasta`: los bordes ya calculados, en None para el tramo -1.
    - `etiqueta`: el texto listo para mostrar, para que cada cliente no arme
      el suyo y terminen distintos.
    - `cantidad` y `porcentaje` sobre el total del filtro.
    - `acumulado_desde`: cuántos mensajes hay en este tramo y en todos los de
      más confianza. Es la columna que responde la pregunta que motiva la
      tabla: "si corto en 0,7, ¿con cuántos mensajes me quedo?". Los que no
      tienen confianza guardada quedan afuera de este acumulado: no se puede
      afirmar que estén por encima de ningún corte.
    """
    _validar_filtros_mensajes(fecha_inicio, fecha_fin, prob_min, prob_max)
    filas = crud.distribucion_probabilidad_idioma(
        db, id_sm, fecha_inicio, fecha_fin, idiomas, prob_min, prob_max
    )

    bins = crud.BINS_PROBABILIDAD
    ancho = 1 / bins
    # `count` vuelve como Decimal cuando hay SUM de por medio (el camino con
    # filtro de red social): se normaliza a int acá, igual que en el resto de
    # las estadísticas.
    conteos = {int(row.tramo): int(row.cantidad) for row in filas}
    total = sum(conteos.values())

    salida = []
    # De mayor a menor confianza: así el acumulado se calcula de una pasada, y
    # además es el orden en el que se lee ("de 0,9 para arriba tengo X").
    acumulado = 0
    for tramo in range(bins - 1, -1, -1):
        cantidad = conteos.get(tramo, 0)
        acumulado += cantidad
        desde = round(tramo * ancho, 2)
        hasta = round((tramo + 1) * ancho, 2)
        salida.append({
            "tramo": tramo,
            "desde": desde,
            "hasta": hasta,
            # El último tramo cierra en 1,00 inclusive; los demás son abiertos
            # a la derecha. Se nota en la etiqueta para que no parezca que el
            # 1,00 se perdió en el camino.
            "etiqueta": f"{desde:.2f} – {hasta:.2f}" + ("" if tramo < bins - 1 else " (incl.)"),
            "cantidad": cantidad,
            "porcentaje": (100 * cantidad / total) if total else 0.0,
            "acumulado_desde": acumulado,
        })

    sin_probabilidad = conteos.get(crud.TRAMO_SIN_PROBABILIDAD, 0)
    if sin_probabilidad:
        salida.append({
            "tramo": crud.TRAMO_SIN_PROBABILIDAD,
            "desde": None,
            "hasta": None,
            "etiqueta": "sin confianza guardada",
            "cantidad": sin_probabilidad,
            "porcentaje": (100 * sin_probabilidad / total) if total else 0.0,
            "acumulado_desde": None,
        })

    return {"total": total, "tramos": salida}


@app.get("/mensajes/estadisticas/por-idioma")
def estadisticas_mensajes_por_idioma(
    id_sm: Optional[int] = None,
    fecha_inicio: Optional[date] = None,
    fecha_fin: Optional[date] = None,
    idiomas: Optional[list[str]] = Query(default=None),
    prob_min: Optional[float] = None,
    prob_max: Optional[float] = None,
    db: Session = Depends(get_db),
):
    """Cantidad de mensajes por idioma detectado, opcionalmente filtrado
    por red social, franja de fechas, idioma(s) y rango de confianza.

    Los mensajes sin idioma detectado todavía (`language_m IS NULL`) no
    aparecen: no son un idioma, son trabajo pendiente de `detectLanguage.py`.
    Por lo mismo, el valor especial `sin_detectar` no tiene sentido acá: si es
    lo único que se pide, la respuesta es una lista vacía.

    Con `prob_min`/`prob_max` puestos, la `cantidad` de cada idioma es la de ese
    rango de confianza, y el promedio que la acompaña también.
    """
    _validar_filtros_mensajes(fecha_inicio, fecha_fin, prob_min, prob_max)
    filas = crud.estadisticas_mensajes_por_idioma(
        db, id_sm, fecha_inicio, fecha_fin, idiomas, prob_min, prob_max
    )
    # `count` y `avg` de MariaDB vuelven como Decimal: se convierten acá para
    # que el JSON tenga números y no strings, y el frontend no tenga que
    # adivinar el tipo.
    return [
        {
            "idioma": row.idioma,
            "cantidad": int(row.cantidad),
            "probabilidad_promedio": (
                float(row.probabilidad_promedio)
                if row.probabilidad_promedio is not None
                else None
            ),
        }
        for row in filas
    ]


# ── Endpoints de Schedule ─────────────────────────────────────────────────────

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


@app.get("/scheduler/jobs")
def listar_jobs(db: Session = Depends(get_db)):
    """Lista todos los schedules con el nombre de su red social."""
    filas = crud.listar_schedules(db)
    return [row._asdict() for row in filas]


@app.get("/scheduler/solapamientos")
def listar_solapamientos(db: Session = Depends(get_db)):
    """Ventanas habilitadas demasiado juntas para un worker único.

    Endpoint propio y no parte de `/scheduler/salud`: ese sirve el último
    reporte que dejó el orquestador al pararse y da 404 mientras no hubo
    ninguna parada. Esto es un chequeo en vivo contra la base, y es lo único
    que cubre los schedules que ya estaban creados.
    """
    return crud.solapamientos(db)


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
        return {"id_schedule": nuevo.id_schedule,
                "mensaje": "Schedule creado correctamente",
                "advertencias": _avisos_de(db, nuevo.id_schedule)}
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
        return {"id_schedule": actualizado.id_schedule,
                "mensaje": "Schedule actualizado correctamente",
                "advertencias": _avisos_de(db, actualizado.id_schedule)}
    except HTTPException:
        raise
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(e))


@app.delete("/scheduler/jobs/{id_schedule}")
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


@app.get("/preprocessing/coverage")
def preprocessing_coverage(db: Session = Depends(get_db)):
    """Mensajes procesados por cada pipeline, sobre todo el corpus. Sólo
    aparecen los pipelines que ya procesaron algo."""
    return [row._asdict() for row in crud.preprocessing_coverage(db)]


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


@app.get("/scheduler/logs/huerfanos")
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


@app.get("/scheduler/jobs/{id_schedule}/logs")
def listar_logs_de_job(id_schedule: int):
    """Corridas de un schedule, de la más reciente a la más vieja.

    No consulta la base: los logs son archivos en el volumen compartido.
    """
    return joblog.listar_logs("collection", prefijo=joblog.prefijo_schedule(id_schedule))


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
        return {"nombre": nombre, "lineas": joblog.leer_log("collection", nombre)}
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail=f"No hay log para la corrida '{nombre}'")
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


# ── Endpoints de Snapshot ─────────────────────────────────────────────────────


# ── Configuración del corpus ─────────────────────────────────────────────────

@app.get("/collection/config")
def config_de_recoleccion(db: Session = Depends(get_db)):
    """La ventana vigente del corpus y cuándo se movió por última vez."""
    cfg = crud.config_de_recoleccion(db)
    inicio, fin = cfg["ventana"]
    return {
        "anio": cfg["anio"],
        "anio_inicio": cfg["anio_inicio"],
        "ventana_utc": {"desde": inicio, "hasta": fin},
        "cambiada_en": cfg["cambiada_en"],
        "cobertura": crud.cobertura_de_la_ventana(db),
    }


@app.put("/collection/config/anio")
def avanzar_ventana(payload: AnioUpdate, db: Session = Depends(get_db)):
    """Mueve la ventana del corpus. Sin `forzar`, sólo al año siguiente.

    Endpoint propio y no un PATCH genérico porque **son escrituras que tienen
    que ir juntas**: el año, la marca que invalida las pasadas hechas sobre el
    año anterior y —si el año forzado baja del piso— el piso mismo. Separadas,
    mover la ventana no recolectaría nada nuevo y no habría forma de darse
    cuenta.

    409 y no 422 al rechazar un salto sin `forzar`: el payload está bien armado,
    lo que no admite el movimiento es el estado actual de la ventana.

    El texto del resultado lo arma `crud`: cambia según la dirección, y lo que
    hay que decir sobre saltear, volver o rehacer es dominio y no presentación.
    """
    try:
        r = crud.avanzar_ventana(db, payload.anio, forzar=payload.forzar)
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
        "desde": r["desde"],
        "forzado": r["forzado"],
        "piso_nuevo": r["piso_nuevo"],
        "mensaje": r["mensaje"],
    }


@app.get("/collection/cobertura")
def cobertura(id_sm: Optional[int] = None, db: Session = Depends(get_db)):
    """Cuántos foros faltan para que el año en curso esté cubierto.

    En cero, el año cerró: es el momento de congelar un snapshot y avanzar al
    siguiente.
    """
    return crud.cobertura_de_la_ventana(db, id_sm)


# ── Foros: canales, subreddits, hilos ─────────────────────────────────

@app.get("/collection/foros")
def foros_con_estado(id_sm: Optional[int] = None, db: Session = Depends(get_db)):
    """Lo que el recolector recorre, con su estado frente al año en curso."""
    return crud.foros_con_estado(db, id_sm)


@app.post("/collection/foros", status_code=201)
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


@app.patch("/collection/foros/{id_f}")
def actualizar_foro(id_f: int, payload: ForoUpdate, db: Session = Depends(get_db)):
    """Corrige el identificador de un foro. Sin él, el recolector lo saltea."""
    try:
        crud.actualizar_identificador(db, id_f, payload.external_id_f.strip())
        db.commit()
        return {"mensaje": "Identificador actualizado"}
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(e))


@app.delete("/collection/foros/{id_f}")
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
    # Afuera del try: el `except Exception` de abajo convertiría el 400 en
    # otro 400 con el detalle aplanado a string.
    params = payload.params_r or {}
    _validar_filtros_mensajes(None, None, params.get("prob_min"), params.get("prob_max"))
    _validar_foros_de_run(db, params)
    try:
        if payload.is_training_r and payload.id_mi is not None:
            instancia = db.get(ModelInstance, payload.id_mi)
            if instancia and instancia.training_run_1:
                raise HTTPException(status_code=400, detail="La instancia de modelo ya posee un entrenamiento previo. Solo se permiten corridas de inferencia.")

        nuevo = crud.crear_run(
            db,
            id_pp=payload.id_pp,
            id_mi=payload.id_mi,
            id_ss=payload.id_ss,
            id_u=payload.id_u,
            desc_r=payload.desc_r,
            params_r=payload.params_r,
            is_training_r=payload.is_training_r,
            for_cluster=payload.for_cluster,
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


@app.post("/runs/{id_r}/interrupt")
def interrupt_run(id_r: int, db: Session = Depends(get_db)):
    """Saca de la cola un run en READY: lo pasa a INTERRUPTED. Vuelve con
    `/reintentar`."""
    if crud.obtener_run(db, id_r) is None:
        raise HTTPException(status_code=404, detail=f"Run {id_r} no encontrado")
    if not crud.interrupt_run(db, id_r):
        raise HTTPException(
            status_code=409,
            detail=f"El run {id_r} ya no está en READY: puede que el orquestador lo haya tomado",
        )
    db.commit()
    return {"id_r": id_r, "mensaje": "Run interrumpido"}


@app.delete("/runs/{id_r}")
def delete_run(id_r: int, db: Session = Depends(get_db)):
    """Borra un run en INTERRUPTED o ERROR que no tenga resultados."""
    try:
        crud.delete_run(db, id_r)
        db.commit()
        return {"id_r": id_r, "mensaje": "Run borrado"}
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except ValueError as e:
        db.rollback()
        raise HTTPException(status_code=409, detail=str(e))
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(e))


# ── Endpoints de Evaluación ───────────────────────────────────────────────────
# La tabla `evaluation` es otra cola del orquestador de procesamiento: acá sólo
# se encola y se lee. El cálculo lo hace `lib/evaluation` desde el orquestador.

@app.get("/evaluation-methods")
def list_evaluation_methods(db: Session = Depends(get_db)):
    """Catálogo de métodos de evaluación."""
    return [
        {"id_em": m.id_em, "name_em": m.name_em, "desc_em": m.desc_em}
        for m in crud.list_evaluation_methods(db)
    ]


@app.get("/evaluations")
def list_all_evaluations(db: Session = Depends(get_db)):
    """Las evaluaciones de todos los runs, con el resultado global y no el
    detalle: `source_flow` guarda conteos por tópico y por foro, y la vista
    de conjunto no los necesita. El detalle sigue en `/runs/{id_r}/evaluations`."""
    return [
        {
            "id_r": ev.id_r,
            "id_em": ev.id_em,
            "name_em": ev.evaluation_method_1.name_em,
            "status_ev": ev.status_ev,
            "global": (ev.results_ev or {}).get("global"),
            "error": (ev.results_ev or {}).get("error"),
        }
        for ev in crud.list_all_evaluations(db)
    ]


@app.get("/runs/{id_r}/evaluations")
def list_run_evaluations(id_r: int, db: Session = Depends(get_db)):
    """Las evaluaciones de un run, con su estado y su resultado."""
    if crud.obtener_run(db, id_r) is None:
        raise HTTPException(status_code=404, detail=f"Run {id_r} no encontrado")
    return [
        {
            "id_em": ev.id_em,
            "name_em": ev.evaluation_method_1.name_em,
            "status_ev": ev.status_ev,
            "results_ev": ev.results_ev,
        }
        for ev in crud.list_evaluations(db, id_r)
    ]


@app.post("/runs/{id_r}/evaluations", status_code=201)
def enqueue_evaluation(id_r: int, payload: EvaluationCreate, db: Session = Depends(get_db)):
    """Encola un método sobre un run. La API no espera a que termine.

    Sólo se evalúan runs de modelo terminados: uno de preprocesamiento no
    tiene tópicos, y uno que sigue corriendo todavía no los guardó.

    Un método ya aplicado se rechaza (409), salvo que esté en ERROR o
    INTERRUPTED (reintento) o que venga `force` y esté FINISHED (recalcular).
    """
    run = crud.obtener_run(db, id_r)
    if run is None:
        raise HTTPException(status_code=404, detail=f"Run {id_r} no encontrado")
    if crud.get_evaluation_method(db, payload.id_em) is None:
        raise HTTPException(status_code=404, detail=f"Método de evaluación {payload.id_em} no encontrado")
    if run.id_mi is None or run.status_r != "FINISHED":
        raise HTTPException(
            status_code=400,
            detail="Sólo se pueden evaluar runs de modelo en estado FINISHED",
        )
    try:
        crud.enqueue_evaluation(db, id_r, payload.id_em, force=payload.force)
        db.commit()
        return {"id_r": id_r, "id_em": payload.id_em, "mensaje": "Evaluación encolada correctamente"}
    except ValueError as e:
        db.rollback()
        raise HTTPException(status_code=409, detail=str(e))
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(e))


# ── Endpoints de runs compartidos ─────────────────────────────────────────────
# Un run se pasa a otra base como una ficha JSON: con qué se hizo y qué dieron
# sus evaluaciones. Quien la recibe la guarda en `imported_run`, que no depende
# de sus mensajes, su pipeline ni sus modelos. Pesa decenas de KB, así que va
# por acá y no por un comando como el corpus.

def _imported_run_a_dict(row) -> dict:
    return {
        "id_ir": row.id_ir,
        "author_ir": row.author_ir,
        "origin_id_r_ir": row.origin_id_r_ir,
        "origin_date_ir": row.origin_date_ir,
        "model_ir": row.model_ir,
        "desc_ir": row.desc_ir,
        "date_ir": row.date_ir,
    }


@app.get("/runs/{id_r}/exportar/ficha")
def exportar_run_ficha(id_r: int, db: Session = Depends(get_db)):
    """La ficha de un run de modelo terminado, para importar en otra base con
    `POST /runs-importados`."""
    try:
        ficha = crud.run_ficha(db, id_r)
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=409, detail=str(e))
    return Response(
        content=json.dumps(ficha, ensure_ascii=False, indent=2),
        media_type="application/json",
        headers={"Content-Disposition": f'attachment; filename="run_{id_r}_ficha.json"'},
    )


@app.get("/runs-importados")
def list_imported_runs(db: Session = Depends(get_db)):
    """Los runs importados de otras bases, sin su ficha."""
    return [_imported_run_a_dict(r) for r in crud.list_imported_runs(db)]


@app.post("/runs-importados", status_code=201)
async def import_run_ficha(response: Response, archivo: UploadFile = File(...),
                           db: Session = Depends(get_db)):
    """Importa la ficha que devuelve `GET /runs/{id_r}/exportar/ficha`.

    Reimportar la ficha de un run que ya estaba la pisa (200 en vez de 201).
    Se rechaza entera (409) si trae métodos que no están en el catálogo de esta
    base o si es de un run propio. `avisos` dice si el snapshot coincide con
    alguno de acá; no impide importar.
    """
    contenido = await archivo.read()
    try:
        ficha = json.loads(contenido.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as e:
        raise HTTPException(status_code=400, detail=f"El archivo no es un JSON válido: {e}")

    try:
        row, created, avisos = crud.import_run_ficha(db, ficha)
        db.commit()
    except crud.FichaConflict as e:
        db.rollback()
        raise HTTPException(status_code=409, detail=str(e))
    except ValueError as e:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(e))

    if not created:
        response.status_code = 200
    return {**_imported_run_a_dict(row), "creado": created, "avisos": avisos}


@app.get("/runs-importados/{id_ir}")
def get_imported_run(id_ir: int, db: Session = Depends(get_db)):
    """Un run importado con su ficha completa."""
    row = crud.get_imported_run(db, id_ir)
    if row is None:
        raise HTTPException(status_code=404, detail=f"Run importado {id_ir} no encontrado")
    return {**_imported_run_a_dict(row), "ficha_ir": row.ficha_ir}


@app.get("/runs-importados/{id_ir}/evaluations")
def list_imported_run_evaluations(id_ir: int, db: Session = Depends(get_db)):
    """Las evaluaciones de un run importado, con la misma forma que
    `/runs/{id_r}/evaluations` para que la página las lea igual. `id_em` es el
    del catálogo de esta base, emparejado por nombre."""
    row = crud.get_imported_run(db, id_ir)
    if row is None:
        raise HTTPException(status_code=404, detail=f"Run importado {id_ir} no encontrado")
    ids = {m.name_em: m.id_em for m in crud.list_evaluation_methods(db)}
    return [
        {
            "id_em": ids.get(ev["name_em"]),
            "name_em": ev["name_em"],
            "status_ev": "FINISHED",
            "results_ev": ev["results_ev"],
        }
        for ev in row.ficha_ir["evaluations"]
    ]


@app.delete("/runs-importados/{id_ir}")
def delete_imported_run(id_ir: int, db: Session = Depends(get_db)):
    """Borra un run importado. Es una copia: se puede volver a importar."""
    try:
        crud.delete_imported_run(db, id_ir)
        db.commit()
        return {"id_ir": id_ir, "mensaje": "Run importado borrado"}
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e))


def _fechas_de_run(run) -> tuple[Optional[date], Optional[date]]:
    """Rango de fechas de un run, leído de `params_r` con las mismas claves
    que ya entiende `crud.mensajes_para_run` ('fecha_inicio' / 'fecha_fin',
    string ISO 'YYYY-MM-DD'). Ninguna de las dos es obligatoria."""
    params = run.params_r or {}
    fecha_inicio = date.fromisoformat(params["fecha_inicio"]) if params.get("fecha_inicio") else None
    fecha_fin = date.fromisoformat(params["fecha_fin"]) if params.get("fecha_fin") else None
    return fecha_inicio, fecha_fin


def _cobertura_de_run(db: Session, run) -> dict:
    """Cuántos mensajes de la corrida ya están preprocesados con su pipeline.
    `completo` exige al menos uno: si no, iría al cluster un modelo sin textos."""
    fecha_inicio, fecha_fin = _fechas_de_run(run)
    cobertura = crud.cobertura_preprocesamiento(
        db, run.id_pp, run.id_ss, fecha_inicio, fecha_fin,
        **crud.run_language_filters(run),
        **crud.run_forum_filter(run),
    )
    total, ya_procesados = cobertura["total"], cobertura["ya_procesados"]
    return {
        "total": total,
        "ya_procesados": ya_procesados,
        "faltan": total - ya_procesados,
        "completo": total > 0 and ya_procesados == total,
    }


@app.get("/runs/{id_r}/cobertura")
def cobertura_run(id_r: int, db: Session = Depends(get_db)):
    """
    Para saber qué llevar al cluster: con `completo`, los textos limpios; si no,
    los mensajes crudos para preprocesar allá. En rangos grandes tarda: pedirlo a
    demanda, no en cada refresco.
    """
    run = crud.obtener_run(db, id_r)
    if run is None:
        raise HTTPException(status_code=404, detail=f"Run {id_r} no encontrado")
    return {"id_r": id_r, **_cobertura_de_run(db, run)}


@app.get("/runs/{id_r}/topicos/{id_dt}/mensajes")
def mensajes_de_topico(
    id_r: int,
    id_dt: int,
    # Sin tope práctico: el frontend tiene «Ver todos», y un tópico grande de
    # BERTopic pasa los 10.000 mensajes.
    n: int = Query(20, ge=1, le=1_000_000),
    orden: Literal["probabilidad", "azar", "recientes"] = "probabilidad",
    desde: Optional[date] = Query(None, description="Primer día, incluido (AAAA-MM-DD)."),
    hasta: Optional[date] = Query(None, description="Último día, incluido (AAAA-MM-DD)."),
    db: Session = Depends(get_db),
):
    """
    Los mensajes crudos de un tópico, con red, foro, hilo, fecha, el score de
    la asignación y el texto preprocesado que vio el modelo. `orden`:
    `probabilidad` (los más típicos), `azar` o `recientes`. Con `desde` y/o
    `hasta`, sólo los de esos días (los dos incluidos). `total` es la
    cantidad de mensajes del tópico (en ese rango, si lo hay), no la de los
    devueltos.
    """
    if desde is not None and hasta is not None and desde > hasta:
        raise HTTPException(status_code=422,
                            detail=f"`desde` ({desde}) es posterior a `hasta` ({hasta})")
    resultado = crud.topic_messages(db, id_r, id_dt, n, orden, desde, hasta)
    if resultado is None:
        raise HTTPException(status_code=404,
                            detail=f"El tópico {id_dt} no es del run {id_r}")
    return resultado


@app.get("/runs/{id_r}/topicos/relaciones")
def relaciones_entre_topicos(id_r: int, db: Session = Depends(get_db)):
    """
    Lo que necesita el mapa de tópicos del frontend: los tópicos del run con
    sus palabras y pesos (`keywords_dt`, de donde sale la similitud), en
    cuántos hilos tiene mensajes cada uno y cuántos hilos comparte cada par.
    Todos los pares con al menos un hilo en común, sin recortar.
    """
    if crud.obtener_run(db, id_r) is None:
        raise HTTPException(status_code=404, detail=f"Run {id_r} no encontrado")
    topicos = [
        {"id_dt": t.id_dt, "name_dt": t.name_dt, "keywords_dt": t.keywords_dt,
         "is_outlier_dt": bool(t.is_outlier_dt)}
        for t in crud.topics_of_run(db, id_r)
    ]
    return {"topicos": topicos, **crud.topic_shared_threads(db, id_r)}


@app.get("/runs/{id_r}/topicos/por-dia")
def topicos_por_dia(id_r: int, db: Session = Depends(get_db)):
    """
    Cuántos mensajes tuvo cada tópico del run en cada día, para ver qué temas
    pesaron más y cuándo. `topicos` trae las palabras de cada uno para
    nombrarlos; `filas` una fila por (tópico, día) con al menos un mensaje.
    """
    if crud.obtener_run(db, id_r) is None:
        raise HTTPException(status_code=404, detail=f"Run {id_r} no encontrado")
    topicos = [
        {"id_dt": t.id_dt, "name_dt": t.name_dt, "keywords_dt": t.keywords_dt,
         "is_outlier_dt": bool(t.is_outlier_dt)}
        for t in crud.topics_of_run(db, id_r)
    ]
    return {"topicos": topicos, "filas": crud.topic_counts_by_day(db, id_r)}


@app.get("/runs/{id_r}/exportar/csv")
def exportar_run_csv(id_r: int, db: Session = Depends(get_db)):
    """
    CSV con el universo de mensajes que le corresponden a esta corrida —
    scope de `run.id_ss` + el rango de fechas, el filtro de idioma/confianza y
    los foros de `run.params_r` — para llevar al cluster junto con
    `GET /runs/{id_r}/exportar/yaml`.

    Mismo formato de columnas que `/mensajes/exportar` (`id_m`, `red_social`,
    `foro`, `thread`, `fecha`, `mensaje`): es justamente el contrato de CSV
    de entrada que espera `orchestrators/cluster/cluster_preprocessing`
    (`COLUMNAS_ENTRADA_REQUERIDAS`).
    """
    run = crud.obtener_run(db, id_r)
    if run is None:
        raise HTTPException(status_code=404, detail=f"Run {id_r} no encontrado")

    fecha_inicio, fecha_fin = _fechas_de_run(run)

    nombre_archivo = f"run_{id_r}_mensajes.csv"
    return StreamingResponse(
        _generar_csv_mensajes(
            fecha_inicio, fecha_fin, id_sm=None, id_ss=run.id_ss,
            **crud.run_language_filters(run),
            **crud.run_forum_filter(run),
        ),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{nombre_archivo}"'},
    )


@app.get("/runs/{id_r}/exportar/yaml")
def exportar_run_yaml(id_r: int, db: Session = Depends(get_db)):
    """
    YAML de configuración para correr esta `run` en el cluster: un bloque
    `run:` con los IDs que necesita `POST /runs/{id_r}/importar` para volver
    a encontrar esta fila, y (salvo que ya esté todo procesado) un bloque
    `pipeline:` en el mismo formato que ya entiende
    `orchestrators/cluster/cluster_preprocessing` (`from_file_steps`).

    `preprocesamiento_ya_aplicado` sale de `crud.cobertura_preprocesamiento`
    sobre el mismo scope que usa el CSV: si TODOS los mensajes del scope ya
    tienen `MessageVersion` para `run.id_pp`, no tiene sentido mandar un
    `pipeline:` para que el cluster reprocese — se omite esa clave entera y
    el flag queda en `true`. Con un scope vacío (`total == 0`) el flag queda
    en `false`: no hay nada "ya aplicado" sobre cero mensajes, y omitir
    `pipeline:` ahí dejaría un YAML sin ninguna instrucción útil.

    Nota: la lectura real de este flag del lado de un ejecutor de MODELO
    (`lib/nlp_processor`, todavía no existe) queda pendiente de confirmar
    con quien lo esté armando — ver el informe, sección de preguntas
    abiertas. `orchestrators/cluster/cluster_preprocessing` no lo lee (ver su
    README, "El bloque run: (opcional)").
    """
    run = crud.obtener_run(db, id_r)
    if run is None:
        raise HTTPException(status_code=404, detail=f"Run {id_r} no encontrado")

    ya_aplicado = _cobertura_de_run(db, run)["completo"]

    doc: dict[str, Any] = {
        "run": {
            "id_r": run.id_r,
            "desc_r": run.desc_r,
            "id_pp": run.id_pp,
            "id_ss": run.id_ss,
            "id_mi": run.id_mi,
            "preprocesamiento_ya_aplicado": ya_aplicado,
            "exportado_el": datetime.now().isoformat(timespec="seconds"),
        }
    }

    if run.id_mi is not None:
        # Lo que lee `orchestrators/cluster/cluster_modeling`: la instancia tal cual está
        # en la base, con sus params_mi sin tocar (los separa `separar_config`)...
        mi = run.model_instance_1
        params = dict(mi.params_mi or {})
        # ...salvo el prompt del modelo LLM: en la base es el id de un archivo del
        # catálogo (lib/prompts_llm), que el cluster no tiene porque no se versiona.
        # Va el prompt completo, que el modelo acepta en lugar del id.
        if isinstance(params.get("prompt"), str):
            try:
                params["prompt"] = prompts_llm.leer(params["prompt"])
            except (prompts_llm.PromptNoEncontrado, prompts_llm.PromptInvalido) as e:
                raise HTTPException(
                    status_code=409,
                    detail=f"La instancia '{mi.name_mi}' usa un prompt que no se puede exportar: {e}",
                )
        doc["modelo"] = {
            "nombre": mi.model_1.name_mdl,
            "id_mi": run.id_mi,
            "instancia": mi.name_mi,
            "entrenar": bool(run.is_training_r),
            "params": params,
        }
        if not run.is_training_r:
            # Para que `cluster/lanzar.sh` encuentre el modelo con el que se infiere.
            entrenamiento = mi.training_run_1
            if entrenamiento is None:
                raise HTTPException(
                    status_code=409,
                    detail=(
                        f"La corrida {id_r} es de inferencia, pero la instancia "
                        f"'{mi.name_mi}' no tiene ninguna corrida de entrenamiento."
                    ),
                )
            doc["modelo"]["run_entrenamiento"] = entrenamiento.id_r
            doc["modelo"]["entrenamiento_en_cluster"] = crud.es_run_de_cluster(entrenamiento)

    if not ya_aplicado:
        resultado = crud.obtener_pipeline_con_pasos(db, run.id_pp)
        if resultado is None:
            raise HTTPException(
                status_code=404, detail=f"El pipeline {run.id_pp} de esta corrida no existe"
            )
        pipeline, pasos = resultado

        steps = []
        for paso in pasos:
            params = dict(paso.params_p or {})
            if "modulo" not in params:
                # Mismo chequeo que hace from_db_steps/from_file_steps más
                # tarde: mejor fallar acá, al exportar, que mandar al
                # cluster un YAML que from_file_steps va a rechazar recién
                # al arrancar la corrida real.
                raise HTTPException(
                    status_code=409,
                    detail=(
                        f"El paso '{paso.name_p}' (id_p={paso.id_p}) del pipeline "
                        f"'{pipeline.name_pp}' no tiene 'modulo' en params_p; no se "
                        "puede exportar un YAML ejecutable para este pipeline."
                    ),
                )
            steps.append(params)

        doc["pipeline"] = {"name": pipeline.name_pp, "steps": steps}

    yaml_texto = yaml.safe_dump(doc, sort_keys=False, allow_unicode=True, default_flow_style=False)
    nombre_archivo = f"run_{id_r}_config.yaml"
    return Response(
        content=yaml_texto,
        media_type="application/x-yaml",
        headers={"Content-Disposition": f'attachment; filename="{nombre_archivo}"'},
    )


@app.post("/runs/{id_r}/importar")
async def importar_run(id_r: int, archivo: UploadFile = File(...), db: Session = Depends(get_db)):
    """
    Guarda en `message_versions` el CSV de `cluster_preprocessing` (`id_m` y
    `mensaje_procesado`). El resultado de un modelo va por `/importar/modelo`.

    El CSV no dice de qué corrida es, y sus textos se guardan como versiones del
    pipeline de esta: uno ajeno corrompe datos sin aviso. Antes de escribir se
    rechaza (409) si el nombre es `run_<ID>_...` de otra corrida, o si algún
    `id_m` cae fuera del alcance de esta (el mismo que arma el CSV de exportación).

    Solo cierra en FINISHED una corrida sin modelo. Una con modelo la cierra el
    import del .zip, que la exige en INTERRUPTED y con el preprocesamiento
    completo: por eso el CSV va primero y acá el estado no se toca. En una con
    modelo ya terminada también se acepta, para completar una que se cerró sin él.
    """
    run = crud.obtener_run(db, id_r)
    if run is None:
        raise HTTPException(status_code=404, detail=f"Run {id_r} no encontrado")

    # Ataja lo que el chequeo del alcance no ve: otra corrida con las mismas
    # fechas y otro pipeline. Un archivo renombrado no se puede juzgar.
    del_nombre = re.match(r"run_(\d+)_", Path(archivo.filename or "").name)
    if del_nombre and int(del_nombre.group(1)) != id_r:
        raise HTTPException(
            status_code=409,
            detail=(
                f"El archivo '{archivo.filename}' es de la corrida {del_nombre.group(1)}, "
                f"no de la {id_r}."
            ),
        )

    contenido = await archivo.read()
    try:
        texto = contenido.decode("utf-8")
    except UnicodeDecodeError as e:
        raise HTTPException(status_code=400, detail=f"El archivo no es UTF-8 válido: {e}")

    lector = csv.DictReader(io.StringIO(texto))
    columnas_requeridas = {"id_m", "mensaje_procesado"}
    if lector.fieldnames is None or not columnas_requeridas.issubset(lector.fieldnames):
        raise HTTPException(
            status_code=400,
            detail=(
                "El CSV tiene que traer las columnas 'id_m' y 'mensaje_procesado' "
                "(la salida de orchestrators/cluster/cluster_preprocessing). "
                f"Encontradas: {lector.fieldnames}."
            ),
        )

    filas: list[tuple[int, str]] = []
    for fila_num, fila in enumerate(lector, start=2):  # la 1 es el encabezado
        id_m_crudo = fila.get("id_m")
        if not id_m_crudo:
            continue
        try:
            id_m = int(id_m_crudo)
        except ValueError:
            raise HTTPException(
                status_code=400,
                detail=f"id_m inválido en la fila {fila_num}: {id_m_crudo!r}",
            )
        filas.append((id_m, fila.get("mensaje_procesado") or ""))

    TAMANO_LOTE = 2000
    ids = sorted({id_m for id_m, _ in filas})
    fecha_inicio, fecha_fin = _fechas_de_run(run)
    en_alcance = sum(
        crud.contar_ids_en_alcance(
            db, ids[i:i + TAMANO_LOTE], run.id_ss, fecha_inicio, fecha_fin,
            **crud.run_language_filters(run),
            **crud.run_forum_filter(run),
        )
        for i in range(0, len(ids), TAMANO_LOTE)
    )
    if en_alcance < len(ids):
        raise HTTPException(
            status_code=409,
            detail=(
                f"{len(ids) - en_alcance} de los {len(ids)} mensajes del CSV no son de "
                f"la corrida {id_r} (quedan fuera de sus fechas, snapshot, idioma o foros, o no "
                "están en esta base). "
                "¿Es el CSV de otra corrida? No se importó nada."
            ),
        )

    importados = 0
    try:
        for i in range(0, len(filas), TAMANO_LOTE):
            lote = filas[i:i + TAMANO_LOTE]
            crud.guardar_versiones_mensajes(db, run.id_pp, lote)
            importados += len(lote)

        con_modelo = run.id_mi is not None
        estado = run.status_r if con_modelo else "FINISHED"
        if not con_modelo:
            # El CSV no dice cuándo corrió: queda la hora del import.
            crud.registrar_ejecucion_cluster(db, id_r)
            crud.cerrar_run(db, id_r, "FINISHED")
        db.commit()
    except HTTPException:
        db.rollback()
        raise
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=400, detail=f"Error al importar: {e}")

    if con_modelo and estado == "INTERRUPTED":
        mensaje = (
            f"Se importaron {importados} versiones de mensajes. Ahora importá el .zip "
            "del modelo: cierra la corrida."
        )
    elif con_modelo:
        mensaje = f"Se importaron {importados} versiones de mensajes."
    else:
        mensaje = f"Se importaron {importados} versiones de mensajes; la corrida quedó FINISHED."
    return {"id_r": id_r, "importados": importados, "status_r": estado, "mensaje": mensaje}


@app.get("/runs/{id_r}/exportar/textos")
def exportar_run_textos(id_r: int, db: Session = Depends(get_db)):
    """
    CSV `id_m,mensaje_procesado,id_t` con los textos ya limpios de la corrida: la
    entrada de `cluster_modeling` cuando no hace falta preprocesar en el cluster.

    409 si el preprocesamiento está incompleto: el modelo correría sobre una parte
    de los mensajes. Ahí va el CSV crudo y el cluster preprocesa.
    """
    run = crud.obtener_run(db, id_r)
    if run is None:
        raise HTTPException(status_code=404, detail=f"Run {id_r} no encontrado")

    cobertura = _cobertura_de_run(db, run)
    if cobertura["total"] == 0:
        raise HTTPException(
            status_code=409,
            detail=f"La corrida {id_r} no tiene mensajes en su rango: no hay textos para exportar.",
        )
    if not cobertura["completo"]:
        raise HTTPException(
            status_code=409,
            detail=(
                f"Faltan preprocesar {cobertura['faltan']} de {cobertura['total']} mensajes de "
                f"la corrida {id_r}. Llevá al cluster el CSV de mensajes y la configuración: "
                "allá se preprocesa y después corre el modelo."
            ),
        )

    def generar():
        # Sesión propia, por el mismo motivo que `_generar_csv_mensajes`.
        session = next(get_session())
        buffer = io.StringIO()
        writer = csv.writer(buffer)
        try:
            corrida = crud.obtener_run(session, id_r)
            writer.writerow(["id_m", "mensaje_procesado", "id_t"])
            query = crud.mensajes_limpios_para_run(session, corrida).execution_options(stream_results=True)
            filas = 0
            for fila in query.yield_per(2000):
                writer.writerow([fila.id_m, fila.clean_message_mv, fila.id_t])
                filas += 1
                if filas % 500 == 0:
                    yield buffer.getvalue()
                    buffer.seek(0)
                    buffer.truncate(0)
            yield buffer.getvalue()
        finally:
            session.close()

    return StreamingResponse(
        generar(),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="run_{id_r}_textos.csv"'},
    )


def _inicio_del_manifiesto(manifiesto: dict) -> Optional[datetime]:
    """Cuándo arrancó el modelo en el cluster. None si el manifiesto no lo dice: no
    frena el import."""
    try:
        return datetime.fromisoformat(manifiesto["inicio"])
    except (KeyError, TypeError, ValueError):
        return None


def _leer_zip_de_resultado(contenido: bytes, destino: Path) -> None:
    """Saca del .zip los tres archivos del resultado y los deja en `destino`.

    Acepta los archivos en la raíz del zip o dentro de una carpeta (lo que pasa al
    comprimir la carpeta entera). No extrae nada más: si el zip trae el modelo o
    los embeddings, se ignoran. Lee por nombre en vez de `extractall`, así un zip
    con rutas raras no puede escribir fuera de `destino`.
    """
    try:
        zf = zipfile.ZipFile(io.BytesIO(contenido))
    except zipfile.BadZipFile:
        raise HTTPException(status_code=400, detail="El archivo no es un .zip válido.")
    with zf:
        manifiestos = [n for n in zf.namelist() if n.rsplit("/", 1)[-1] == NOMBRE_MANIFIESTO]
        if len(manifiestos) != 1:
            raise HTTPException(
                status_code=400,
                detail=(
                    f"El zip tiene que traer un solo {NOMBRE_MANIFIESTO} (la carpeta de "
                    f"resultado de cluster_modeling); trae {len(manifiestos)}."
                ),
            )
        prefijo = manifiestos[0][: -len(NOMBRE_MANIFIESTO)]
        for nombre in (NOMBRE_MANIFIESTO, NOMBRE_TOPICOS, NOMBRE_ASIGNACIONES):
            try:
                (destino / nombre).write_bytes(zf.read(prefijo + nombre))
            except KeyError:
                raise HTTPException(status_code=400, detail=f"Al zip le falta {prefijo + nombre}.")


@app.post("/runs/{id_r}/importar/modelo-entrenado")
def importar_modelo_entrenado(id_r: int, archivo: UploadFile = File(...), db: Session = Depends(get_db)):
    """
    Trae a esta PC el modelo que entrenó la corrida en el cluster
    (`run_<ID>_modelo_entrenado.zip`) y lo deja donde lo busca el orquestador
    local, reemplazando el que hubiera.

    `def` y no `async def`: copiar un modelo grande no frena al resto de la API.
    """
    run = crud.obtener_run(db, id_r)
    if run is None:
        raise HTTPException(status_code=404, detail=f"Run {id_r} no encontrado")
    if run.id_mi is None or not run.is_training_r:
        raise HTTPException(
            status_code=409,
            detail=f"La corrida {id_r} no es de entrenamiento: no dejó un modelo entrenado.",
        )

    try:
        zf = zipfile.ZipFile(io.BytesIO(archivo.file.read()))
    except zipfile.BadZipFile:
        raise HTTPException(status_code=400, detail="El archivo no es un .zip válido.")
    with zf, tempfile.TemporaryDirectory() as tmp:
        nombres = zf.namelist()
        if NOMBRE_MANIFIESTO not in nombres:
            raise HTTPException(
                status_code=400,
                detail=(
                    f"Al zip le falta {NOMBRE_MANIFIESTO}: tiene que ser el "
                    "run_<ID>_modelo_entrenado.zip del cluster."
                ),
            )
        manifiesto = json.loads(zf.read(NOMBRE_MANIFIESTO))
        modelo = manifiesto.get("modelo") or {}
        id_r_manifiesto = (manifiesto.get("run") or {}).get("id_r")
        nombre_mdl = run.model_instance_1.model_1.name_mdl
        if id_r_manifiesto != id_r or str(modelo.get("nombre", "")).lower() != nombre_mdl.lower():
            raise HTTPException(
                status_code=409,
                detail=(
                    f"No corresponde a esta corrida: el modelo es de {modelo.get('nombre')!r}, "
                    f"entrenado por la corrida {id_r_manifiesto}."
                ),
            )

        if "modelo.pkl" in nombres:
            temporal = Path(tmp) / "modelo.pkl"
            temporal.write_bytes(zf.read("modelo.pkl"))
            destino = MODELOS_DIR / f"modelo_{run.id_mi}.pkl"
        else:
            internos = [n for n in nombres if n.startswith("modelo/") and not n.endswith("/")]
            if not internos:
                raise HTTPException(status_code=400, detail="El zip no trae modelo.pkl ni una carpeta modelo/.")
            temporal = Path(tmp) / "modelo"
            for nombre in internos:
                relativo = Path(nombre).relative_to("modelo")
                # Que nada se escriba fuera de la carpeta.
                if relativo.is_absolute() or ".." in relativo.parts:
                    raise HTTPException(status_code=400, detail=f"Ruta inválida en el zip: {nombre}")
                (temporal / relativo).parent.mkdir(parents=True, exist_ok=True)
                (temporal / relativo).write_bytes(zf.read(nombre))
            destino = MODELOS_DIR / f"modelo_{run.id_mi}"

        # Se arma al lado y después se reemplaza: un import cortado no deja un
        # modelo roto donde lo busca el orquestador.
        MODELOS_DIR.mkdir(parents=True, exist_ok=True)
        nuevo = destino.with_name(destino.name + ".nuevo")
        if nuevo.is_dir():
            shutil.rmtree(nuevo)
        elif nuevo.exists():
            nuevo.unlink()
        shutil.move(str(temporal), str(nuevo))
        if destino.is_dir():
            shutil.rmtree(destino)
        elif destino.exists():
            destino.unlink()
        nuevo.rename(destino)

    return {
        "id_r": id_r,
        "id_mi": run.id_mi,
        "status_r": run.status_r,
        "mensaje": (
            f"El modelo de la instancia '{run.model_instance_1.name_mi}' quedó en esta PC: "
            "sus inferencias ya pueden correr acá."
        ),
    }


@app.post("/runs/{id_r}/importar/modelo")
def importar_resultado_modelo(id_r: int, archivo: UploadFile = File(...), db: Session = Depends(get_db)):
    """
    Recibe la carpeta de resultado de `orchestrators/cluster/cluster_modeling`
    comprimida en un .zip, la guarda en `dynamic_topics`, `message_dt` y (si la
    instancia tiene `derivar_hilos`, por defecto sí) `thread_dt`, y cierra la
    corrida en FINISHED.

    Usa `crud.guardar_resultado_modelo`, la misma función que usa el orquestador
    local: un resultado importado queda igual que uno corrido acá.

    Se niega (409) si la corrida no es del cluster (`for_cluster`) o no está en
    INTERRUPTED, que es donde espera una corrida del cluster: una en READY o
    RUNNING la puede estar corriendo el orquestador local, y los dos resultados se
    mezclarían. También si el resultado no es de esta corrida: otro modelo, otro
    tipo (entrenamiento o inferencia), otro `id_r` en el manifiesto, o una corrida
    que ya tiene tópicos. Y si a la corrida le falta preprocesamiento: cerrarla
    escondería el import del CSV y la dejaría con tópicos pero sin sus textos.

    Es `def` y no `async def`: la inserción puede tardar y así corre en el pool de
    hilos, sin bloquear el resto de la API mientras tanto.
    """
    run = crud.obtener_run(db, id_r)
    if run is None:
        raise HTTPException(status_code=404, detail=f"Run {id_r} no encontrado")
    if run.id_mi is None:
        raise HTTPException(
            status_code=409,
            detail="Esta corrida es de sólo preprocesamiento: su resultado se importa con /runs/{id_r}/importar.",
        )
    if not crud.es_run_de_cluster(run):
        raise HTTPException(
            status_code=409,
            detail=(
                f"La corrida {id_r} no está marcada para el cluster: la ejecuta el orquestador "
                "local. Para importar un resultado, encolá la tarea con 'Ejecutar en el cluster'."
            ),
        )
    if run.status_r != "INTERRUPTED":
        raise HTTPException(
            status_code=409,
            detail=(
                f"La corrida {id_r} está en {run.status_r}: una corrida del cluster espera el "
                "resultado en INTERRUPTED."
            ),
        )
    if crud.contar_topicos_de_run(db, id_r):
        raise HTTPException(
            status_code=409,
            detail=f"La corrida {id_r} ya tiene tópicos guardados. Para otro resultado, encolá otra corrida.",
        )
    cobertura = _cobertura_de_run(db, run)
    if cobertura["faltan"]:
        raise HTTPException(
            status_code=409,
            detail=(
                "Importá primero el CSV procesado: a la corrida le faltan "
                f"{cobertura['faltan']} de {cobertura['total']} mensajes preprocesados."
            ),
        )

    contenido = archivo.file.read()
    with tempfile.TemporaryDirectory() as tmp:
        _leer_zip_de_resultado(contenido, Path(tmp))
        try:
            salida = leer_salida(tmp)
        except ErrorDeSalida as e:
            raise HTTPException(status_code=400, detail=str(e))

    manifiesto = salida.manifiesto
    mi = run.model_instance_1
    modelo = manifiesto.get("modelo") or {}
    entrena = bool(modelo.get("entrenar", True))
    problemas = []
    if str(modelo.get("nombre", "")).strip().lower() != mi.model_1.name_mdl.strip().lower():
        problemas.append(f"el resultado es de {modelo.get('nombre')!r} y la corrida usa {mi.model_1.name_mdl!r}")
    if entrena != bool(run.is_training_r):
        problemas.append(
            f"el resultado es de {'entrenamiento' if entrena else 'inferencia'} y la corrida "
            f"es de {'entrenamiento' if run.is_training_r else 'inferencia'}"
        )
    id_r_manifiesto = (manifiesto.get("run") or {}).get("id_r")
    if id_r_manifiesto is not None and id_r_manifiesto != id_r:
        problemas.append(f"el resultado se exportó para la corrida {id_r_manifiesto}")
    if problemas:
        raise HTTPException(status_code=409, detail="No corresponde a esta corrida: " + "; ".join(problemas) + ".")

    # `derivar_hilos` se lee de la instancia en la base, que es la fuente de verdad,
    # con las reglas de `separar_config`: verdadero salvo que diga false, y siempre
    # verdadero con `unidad = "hilo"`. Se replican porque la API no importa
    # `lib.nlp_processor` (su imagen no tiene numpy).
    params = mi.params_mi or {}
    derivar_hilos = params.get("unidad") == "hilo" or params.get("derivar_hilos", True) is not False
    try:
        guardados = crud.guardar_resultado_modelo(
            db, id_r, salida.topicos, salida.asignaciones, derivar_hilos=derivar_hilos,
        )
        crud.registrar_ejecucion_cluster(db, id_r, _inicio_del_manifiesto(manifiesto))
        crud.cerrar_run(db, id_r, "FINISHED")
        db.commit()
    except ValueError as e:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=400, detail=f"Error al importar: {type(e).__name__}: {e}")

    return {
        "id_r": id_r,
        **guardados,
        "outliers": manifiesto.get("outliers"),
        "status_r": "FINISHED",
        "mensaje": (
            f"Se importaron {guardados['topicos']} tópicos y {guardados['asig_mensajes']} "
            f"asignaciones de mensajes ({guardados['asig_hilos']} de hilos); la corrida quedó FINISHED."
        ),
    }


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


@app.get("/runs/{id_r}/progress")
def run_progress(id_r: int):
    """Fase, avance y tiempo restante de una corrida, leídos de su log (ver
    `joblog.summarize_progress`). 404 mientras no arrancó, igual que `/log`."""
    try:
        lines = joblog.leer_log("processing", joblog.nombre_corrida_run(id_r))
    except FileNotFoundError:
        raise HTTPException(
            status_code=404,
            detail=f"El run {id_r} todavía no tiene log: no empezó a ejecutarse",
        )
    return joblog.summarize_progress(lines)
