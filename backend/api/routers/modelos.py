"""Modelos de tópicos."""

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from lib.db_manager import crud

from dependencias import get_db
from errores import errores_http
from schemas import ModeloCreate, ModeloUpdate

router = APIRouter()


@router.get("/models")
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


@router.post("/models", status_code=201)
def crear_modelo(payload: ModeloCreate, db: Session = Depends(get_db)):
    """Da de alta un modelo base en el catálogo."""
    with errores_http(db):
        nuevo = crud.crear_modelo(
            db,
            name_mdl=payload.name_mdl,
            desc_mdl=payload.desc_mdl,
            params_mdl=payload.params_mdl,
            trainable_mdl=payload.trainable_mdl,
        )
        db.commit()
        return {"id_mdl": nuevo.id_mdl, "mensaje": "Modelo creado correctamente"}


@router.patch("/models/{id_mdl}")
def actualizar_modelo(id_mdl: int, payload: ModeloUpdate, db: Session = Depends(get_db)):
    """Actualiza un modelo base existente."""
    with errores_http(db, pasa_http=True):
        modelo = crud.actualizar_modelo(db, id_mdl, **payload.dict(exclude_unset=True))
        if modelo is None:
            raise HTTPException(status_code=404, detail="Modelo no encontrado")
        db.commit()
        return {"id_mdl": modelo.id_mdl, "mensaje": "Modelo actualizado correctamente"}


@router.delete("/models/{id_mdl}")
def eliminar_modelo(id_mdl: int, db: Session = Depends(get_db)):
    """Borra un modelo base (siempre que no tenga instancias asociadas)."""
    with errores_http(db, {ValueError: 400}, pasa_http=True):
        modelo = crud.eliminar_modelo(db, id_mdl)
        if modelo is None:
            raise HTTPException(status_code=404, detail="Modelo no encontrado")
        db.commit()
        return {"id_mdl": id_mdl, "mensaje": "Modelo eliminado correctamente"}
