"""
API REST sobre el módulo CRUD existente.
Expone endpoints que el frontend Streamlit va a consumir.
"""

from fastapi import FastAPI, Depends, HTTPException
from sqlalchemy.orm import Session
from sqlalchemy import func
from typing import List
import uvicorn

from database import get_session, check_connection
from models import SocialMedia, Forum, Thread, Message
import crud

app = FastAPI(title="DB-CRUD API", version="1.0.0")


@app.on_event("startup")
def startup():
    check_connection()


# ─────────────────────────────────────────
# Dependency
# ─────────────────────────────────────────
def get_db():
    session = next(get_session())
    try:
        yield session
    finally:
        session.close()


# ─────────────────────────────────────────
# Health check
# ─────────────────────────────────────────
@app.get("/health")
def health():
    return {"status": "ok"}


# ─────────────────────────────────────────
# Estadísticas para los gráficos
# ─────────────────────────────────────────

@app.get("/stats/mensajes-por-anio")
def mensajes_por_anio(db: Session = Depends(get_db)):
    """
    Cantidad de mensajes agrupados por año (de date_m).
    Retorna lista de {anio, cantidad}.
    """
    rows = (
        db.query(
            func.year(Message.date_m).label("anio"),
            func.count(Message.id_m).label("cantidad"),
        )
        .group_by(func.year(Message.date_m))
        .order_by(func.year(Message.date_m))
        .all()
    )
    return [{"anio": r.anio, "cantidad": r.cantidad} for r in rows]


@app.get("/stats/mensajes-por-red-social")
def mensajes_por_red_social(db: Session = Depends(get_db)):
    """
    Cantidad de mensajes agrupados por red social.
    Retorna lista de {red_social, cantidad}.
    """
    rows = (
        db.query(
            SocialMedia.name_sm.label("red_social"),
            func.count(Message.id_m).label("cantidad"),
        )
        .join(Forum, Forum.id_sm == SocialMedia.id_sm)
        .join(Thread, Thread.id_f == Forum.id_f)
        .join(Message, Message.id_t == Thread.id_t)
        .group_by(SocialMedia.name_sm)
        .order_by(func.count(Message.id_m).desc())
        .all()
    )
    return [{"red_social": r.red_social, "cantidad": r.cantidad} for r in rows]


# ─────────────────────────────────────────
# Endpoints CRUD existentes (opcionales)
# ─────────────────────────────────────────

@app.get("/resumen")
def resumen(db: Session = Depends(get_db)):
    return crud.contar_registros(db)


@app.get("/social-media")
def listar_social_media(db: Session = Depends(get_db)):
    items = crud.listar_social_media(db)
    return [{"id": i.id_sm, "nombre": i.name_sm} for i in items]


@app.get("/foros")
def listar_foros(db: Session = Depends(get_db)):
    rows = crud.listar_foros(db)
    return [
        {
            "id": r.id_f,
            "red_social": r.red_social,
            "foro": r.foro,
            "threads": r.threads,
            "ultima_actualizacion": str(r.ultima_actualizacion),
        }
        for r in rows
    ]


if __name__ == "__main__":
    uvicorn.run("main:app", host="0.0.0.0", port=8000, reload=True)
