"""Los tópicos de un run."""

from datetime import date
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from lib.db_manager import crud

from dependencias import get_db

router = APIRouter()


@router.get("/runs/{id_r}/topicos/{id_dt}/mensajes")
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


@router.get("/runs/{id_r}/topicos/relaciones")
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


@router.get("/runs/{id_r}/topicos/por-dia")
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
