"""Prompts del modelo LLM."""

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from fastapi.responses import Response
from sqlalchemy.orm import Session

from lib import prompts_llm
from lib.db_manager import crud

from dependencias import get_db
from schemas import PromptCreate

router = APIRouter()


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


@router.get("/prompts")
def listar_prompts(db: Session = Depends(get_db)):
    """Los prompts del catálogo, sin el texto de las fases, con las instancias que
    usa cada uno. Un archivo roto aparece con `error` en vez de esconderse."""
    en_uso: dict[str, list[str]] = {}
    for i in crud.listar_model_instances(db):
        id_prompt = (i.params_mi or {}).get("prompt")
        if isinstance(id_prompt, str):
            en_uso.setdefault(id_prompt, []).append(i.name_mi)
    return [{**p, "instancias": en_uso.get(p["id"], [])} for p in prompts_llm.listar()]


@router.get("/prompts/{id_prompt}")
def obtener_prompt(id_prompt: str, db: Session = Depends(get_db)):
    """Un prompt completo, con sus tres fases."""
    try:
        prompt = prompts_llm.leer(id_prompt)
    except prompts_llm.PromptNoEncontrado as e:
        raise HTTPException(status_code=404, detail=str(e))
    except prompts_llm.PromptInvalido as e:
        raise HTTPException(status_code=409, detail=e.errores)
    return {**prompt, "instancias": _instancias_con_prompt(db, id_prompt)}


@router.post("/prompts", status_code=201)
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


@router.get("/prompt-variables")
def variables_de_prompt():
    """Las estrategias, con sus fases en orden y las variables que tiene que tener
    la consigna de cada una, más cómo se explica cada estrategia y cada fase.
    Viajan desde acá para que el frontend no repita la lista."""
    return {
        "estrategias": prompts_llm.ESTRATEGIAS,
        "explicaciones": prompts_llm.EXPLICACIONES,
        "fases": prompts_llm.FASES_INFO,
    }


@router.get("/prompts/{id_prompt}/yaml")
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


@router.post("/prompts/importar", status_code=201)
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


@router.delete("/prompts/{id_prompt}")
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
