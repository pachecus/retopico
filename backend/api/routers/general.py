"""Salud de la API, resumen del corpus y redes sociales."""

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import text
from sqlalchemy.orm import Session

from lib.db_manager import crud
from lib.db_manager.database import engine

from dependencias import get_db
from schemas import SocialMediaUpdate

router = APIRouter()


@router.get("/health")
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


@router.get("/resumen")
def resumen(db: Session = Depends(get_db)):
    """Totales por tabla."""
    return crud.contar_registros(db)


@router.get("/social-media")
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


@router.patch("/social-media/{id_sm}")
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
