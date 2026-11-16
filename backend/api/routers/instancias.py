"""Instancias de modelo y sus modelos entrenados."""

import io
import zipfile

import jsonschema
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse, Response
from sqlalchemy.orm import Session

from lib.db_manager import crud
from lib.db_manager.models import Model, ModelInstance

from dependencias import get_db
from schemas import ModelInstanceCreate, ModelInstanceUpdate
from serializadores import _archivo_modelo_en_pc, _modelo_en_pc
from validaciones import _validar_prompt_de_instancia

router = APIRouter()


@router.get("/model-instances")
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


@router.get("/model-instances/{id_mi}/modelo-entrenado")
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


@router.post("/model-instances", status_code=201)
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


@router.patch("/model-instances/{id_mi}")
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


@router.delete("/model-instances/{id_mi}")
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
