"""Schemas Pydantic: el cuerpo que acepta cada endpoint de escritura."""

from datetime import date, time
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field, field_validator

from lib.db_manager import crud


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
