"""Preprocesamiento: módulos, pipelines, cobertura y sandbox."""

from datetime import date
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from lib.db_manager import crud

from dependencias import get_db
from schemas import (
    ModuloPreprocesamientoCreate, ModuloPreprocesamientoUpdate, PipelineCreate, PipelineUpdate,
    SecuenciaPipeline,
)

router = APIRouter()


@router.get("/preprocessing/modules")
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


@router.get("/preprocessing/modules/{id_p}")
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


@router.get("/preprocessing/pipelines")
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


@router.get("/preprocessing/coverage")
def preprocessing_coverage(db: Session = Depends(get_db)):
    """Mensajes procesados por cada pipeline, sobre todo el corpus. Sólo
    aparecen los pipelines que ya procesaron algo."""
    return [row._asdict() for row in crud.preprocessing_coverage(db)]


@router.get("/preprocessing/pipelines/{id_pp}")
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


@router.post("/preprocessing/modules", status_code=201)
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


@router.patch("/preprocessing/modules/{id_p}")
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


@router.delete("/preprocessing/modules/{id_p}")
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


@router.post("/preprocessing/pipelines", status_code=201)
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


@router.patch("/preprocessing/pipelines/{id_pp}")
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


@router.delete("/preprocessing/pipelines/{id_pp}")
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


@router.put("/preprocessing/pipelines/{id_pp}/sequence")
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


@router.get("/preprocessing/sandbox/conteo")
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


@router.get("/preprocessing/sandbox/muestreo")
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
