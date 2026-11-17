"""Validaciones que comparten varios recursos."""

from fastapi import HTTPException
from sqlalchemy.orm import Session

from lib import prompts_llm
from lib.db_manager import crud
from lib.dominio import params_run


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
    if not params_run.tiene_foros(params):
        return
    foros = params_run.foros(params)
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
