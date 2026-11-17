"""La ficha de un run y los runs importados de otra base."""

import json

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from fastapi.responses import Response
from sqlalchemy.orm import Session

from lib.db_manager import crud

from dependencias import get_db
from lib.dominio.estados import FINISHED

router = APIRouter()


# Un run se pasa a otra base como una ficha JSON: con qué se hizo y qué dieron
# sus evaluaciones. Quien la recibe la guarda en `imported_run`, que no depende
# de sus mensajes, su pipeline ni sus modelos. Pesa decenas de KB, así que va
# por acá y no por un comando como el corpus.
def _imported_run_a_dict(row) -> dict:
    return {
        "id_ir": row.id_ir,
        "author_ir": row.author_ir,
        "origin_id_r_ir": row.origin_id_r_ir,
        "origin_date_ir": row.origin_date_ir,
        "model_ir": row.model_ir,
        "desc_ir": row.desc_ir,
        "date_ir": row.date_ir,
    }


@router.get("/runs/{id_r}/exportar/ficha")
def exportar_run_ficha(id_r: int, db: Session = Depends(get_db)):
    """La ficha de un run de modelo terminado, para importar en otra base con
    `POST /runs-importados`."""
    try:
        ficha = crud.run_ficha(db, id_r)
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=409, detail=str(e))
    return Response(
        content=json.dumps(ficha, ensure_ascii=False, indent=2),
        media_type="application/json",
        headers={"Content-Disposition": f'attachment; filename="run_{id_r}_ficha.json"'},
    )


@router.get("/runs-importados")
def list_imported_runs(db: Session = Depends(get_db)):
    """Los runs importados de otras bases, sin su ficha."""
    return [_imported_run_a_dict(r) for r in crud.list_imported_runs(db)]


@router.post("/runs-importados", status_code=201)
async def import_run_ficha(response: Response, archivo: UploadFile = File(...),
                           db: Session = Depends(get_db)):
    """Importa la ficha que devuelve `GET /runs/{id_r}/exportar/ficha`.

    Reimportar la ficha de un run que ya estaba la pisa (200 en vez de 201).
    Se rechaza entera (409) si trae métodos que no están en el catálogo de esta
    base o si es de un run propio. `avisos` dice si el snapshot coincide con
    alguno de acá; no impide importar.
    """
    contenido = await archivo.read()
    try:
        ficha = json.loads(contenido.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as e:
        raise HTTPException(status_code=400, detail=f"El archivo no es un JSON válido: {e}")

    try:
        row, created, avisos = crud.import_run_ficha(db, ficha)
        db.commit()
    except crud.FichaConflict as e:
        db.rollback()
        raise HTTPException(status_code=409, detail=str(e))
    except ValueError as e:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(e))

    if not created:
        response.status_code = 200
    return {**_imported_run_a_dict(row), "creado": created, "avisos": avisos}


@router.get("/runs-importados/{id_ir}")
def get_imported_run(id_ir: int, db: Session = Depends(get_db)):
    """Un run importado con su ficha completa."""
    row = crud.get_imported_run(db, id_ir)
    if row is None:
        raise HTTPException(status_code=404, detail=f"Run importado {id_ir} no encontrado")
    return {**_imported_run_a_dict(row), "ficha_ir": row.ficha_ir}


@router.get("/runs-importados/{id_ir}/evaluations")
def list_imported_run_evaluations(id_ir: int, db: Session = Depends(get_db)):
    """Las evaluaciones de un run importado, con la misma forma que
    `/runs/{id_r}/evaluations` para que la página las lea igual. `id_em` es el
    del catálogo de esta base, emparejado por nombre."""
    row = crud.get_imported_run(db, id_ir)
    if row is None:
        raise HTTPException(status_code=404, detail=f"Run importado {id_ir} no encontrado")
    ids = {m.name_em: m.id_em for m in crud.list_evaluation_methods(db)}
    return [
        {
            "id_em": ids.get(ev["name_em"]),
            "name_em": ev["name_em"],
            "status_ev": FINISHED,
            "results_ev": ev["results_ev"],
        }
        for ev in row.ficha_ir["evaluations"]
    ]


@router.delete("/runs-importados/{id_ir}")
def delete_imported_run(id_ir: int, db: Session = Depends(get_db)):
    """Borra un run importado. Es una copia: se puede volver a importar."""
    try:
        crud.delete_imported_run(db, id_ir)
        db.commit()
        return {"id_ir": id_ir, "mensaje": "Run importado borrado"}
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e))
