"""Recolección: la ventana del corpus y los foros que se recorren."""

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from lib.db_manager import crud

from dependencias import get_db
from schemas import AnioUpdate, ForoCreate, ForoUpdate

router = APIRouter()


@router.get("/collection/config")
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


@router.put("/collection/config/anio")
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


@router.get("/collection/cobertura")
def cobertura(id_sm: Optional[int] = None, db: Session = Depends(get_db)):
    """Cuántos foros faltan para que el año en curso esté cubierto.

    En cero, el año cerró: es el momento de congelar un snapshot y avanzar al
    siguiente.
    """
    return crud.cobertura_de_la_ventana(db, id_sm)


@router.get("/collection/foros")
def foros_con_estado(id_sm: Optional[int] = None, db: Session = Depends(get_db)):
    """Lo que el recolector recorre, con su estado frente al año en curso."""
    return crud.foros_con_estado(db, id_sm)


@router.post("/collection/foros", status_code=201)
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


@router.patch("/collection/foros/{id_f}")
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


@router.delete("/collection/foros/{id_f}")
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
