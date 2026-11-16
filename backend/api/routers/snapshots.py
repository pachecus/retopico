"""Snapshots del corpus."""

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from lib.db_manager import crud

from dependencias import get_db
from schemas import SnapshotCreate

router = APIRouter()


@router.get("/snapshots")
def listar_snapshots(db: Session = Depends(get_db)):
    """Cortes del corpus registrados, del más reciente al más viejo."""
    return crud.listar_snapshots(db)


@router.post("/snapshots", status_code=201)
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
