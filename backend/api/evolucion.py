"""
Evolución de tópicos en el tiempo.

Dos cosas, en su propio archivo para no agrandar `main.py`, que sólo lo incluye:

- **Series**: una serie es un mismo modelo, con los mismos parámetros, entrenado
  sobre ventanas de `largo` días que avanzan de a `largo - superposicion`. Se
  arma con una vista previa (las ventanas y sus mensajes, sin escribir nada) y se
  crea de una vez: una instancia y una tarea de entrenamiento por ventana, porque
  una instancia se entrena una sola vez. Cada tarea lleva `params_r.serie`, que es
  lo que la identifica; el orquestador no lo mira, así que no hace falta ni una
  tabla ni una migración.
- **Análisis**: `POST /evolucion/analizar` recibe los runs de una serie, calcula en
  el momento con `lib.topic_evolution` y devuelve el reporte de la pestaña de
  Evolución. Es de solo lectura.

`lib.topic_evolution` usa numpy, que el resto de la API no necesita: se importa
recién al usar un endpoint, así que la API arranca igual si la imagen no lo tiene,
y el endpoint avisa qué falta.
"""

import re
import unicodedata
from datetime import date
from typing import Any, Literal, Optional

import jsonschema
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, field_validator, model_validator
from sqlalchemy.orm import Session

from lib.db_manager import crud
from lib.db_manager.database import get_session
from lib.db_manager.models import Model, ModelInstance

router = APIRouter(prefix="/evolucion", tags=["evolución de tópicos"])

MAX_VENTANAS = 60
MESES = ["ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic"]


def _get_db():
    session = next(get_session())
    try:
        yield session
    finally:
        session.close()


def _faltan_dependencias(e: ImportError) -> HTTPException:
    return HTTPException(
        status_code=503,
        detail=(
            f"Falta una dependencia de la evolución de tópicos ({e}). Se agregó numpy a "
            "api/requirements.txt: reconstruir la imagen con `docker compose build api` y "
            "recrear el contenedor con `docker compose up -d api`."
        ),
    )


# ── Series ───────────────────────────────────────────────────────────────────

class VentanasIn(BaseModel):
    """Qué período cubre la serie y cómo se corta en ventanas, y sobre qué mensajes."""

    inicio: date
    fin: date
    largo: int = Field(6, ge=1, le=90, description="días de cada ventana")
    superposicion: int = Field(3, ge=0, le=89, description="días que comparte cada ventana con la siguiente")
    id_ss: Optional[int] = Field(None, description="snapshot; sin él la serie no es reproducible")
    idiomas: Optional[list[str]] = None
    foros: Optional[list[int]] = Field(
        None, min_length=1,
        description="id_f de los foros que entran; sin la clave, todos. Para una red social, todos sus foros.",
    )

    @model_validator(mode="after")
    def _coherente(self):
        if self.superposicion >= self.largo:
            raise ValueError("La superposición tiene que ser menor que el largo de la ventana.")
        if self.fin < self.inicio:
            raise ValueError("La fecha de fin es anterior a la de inicio.")
        return self


class SerieIn(VentanasIn):
    """Una serie nueva: el período, el modelo y dónde se corre."""

    nombre: str = Field(min_length=1, max_length=40)
    id_mdl: int
    params_mi: dict[str, Any] = Field(default_factory=dict)
    id_pp: int
    cluster: bool = False
    solo_primera: bool = Field(
        False,
        description="crear sólo la primera ventana, para probar el preprocesamiento y el modelo antes que el resto",
    )

    @field_validator("nombre")
    @classmethod
    def _nombre_usable(cls, nombre: str) -> str:
        nombre = " ".join(nombre.split())
        if not _slug(nombre):
            raise ValueError("El nombre tiene que tener al menos una letra o un número.")
        return nombre


def _slug(texto: str) -> str:
    """`Covid 2020 · 6/3` -> `covid-2020-6-3`, para los nombres de las instancias."""
    plano = unicodedata.normalize("NFKD", texto).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", plano.lower()).strip("-")


def _fecha_corta(d: date) -> str:
    return f"{d.day} {MESES[d.month - 1]}"


def _validar_foros(db: Session, foros: Optional[list[int]]) -> None:
    """Un `id_f` que no existe haría una serie con menos fuentes de las pedidas sin
    avisar. No reusa `_validar_foros_de_run` de `main.py`: `main.py` importa este
    router, e importarlo desde acá sería circular."""
    if foros:
        faltan = crud.foros_inexistentes(db, foros)
        if faltan:
            raise HTTPException(
                status_code=400, detail=f"No existen los foros con id_f {', '.join(map(str, faltan))}",
            )


def _ventanas(datos: VentanasIn) -> list[tuple[date, date]]:
    try:
        from lib.topic_evolution.ventanas import generar_ventanas
    except ImportError as e:
        raise _faltan_dependencias(e)
    try:
        ventanas = generar_ventanas(datos.inicio, datos.fin, datos.largo, datos.superposicion)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    if len(ventanas) > MAX_VENTANAS:
        raise HTTPException(
            status_code=400,
            detail=f"Salen {len(ventanas)} ventanas y el máximo es {MAX_VENTANAS}: acortá el período o "
                   "agrandá el paso (largo menos superposición).",
        )
    return ventanas


def _conteos(db: Session, datos: VentanasIn, ventanas: list[tuple[date, date]]) -> list[int]:
    return [
        crud.contar_mensajes_filtrados(db, desde, hasta, None, datos.id_ss, datos.idiomas or None,
                                       foros=datos.foros)
        for desde, hasta in ventanas
    ]


@router.post("/series/vista-previa")
def vista_previa(payload: VentanasIn, db: Session = Depends(_get_db)):
    """Las ventanas que saldrían y cuántos mensajes tiene cada una. No escribe nada."""
    _validar_foros(db, payload.foros)
    ventanas = _ventanas(payload)
    conteos = _conteos(db, payload, ventanas)
    return {
        "paso": payload.largo - payload.superposicion,
        "ventanas": [
            {"ventana": n, "desde": desde.isoformat(), "hasta": hasta.isoformat(), "mensajes": cantidad}
            for n, ((desde, hasta), cantidad) in enumerate(zip(ventanas, conteos), start=1)
        ],
        "cubre_hasta": ventanas[-1][1].isoformat(),
    }


def _config_de_serie(payload: SerieIn) -> dict[str, Any]:
    """Lo que tiene que coincidir para que dos llamadas sean la misma serie."""
    config = {
        "inicio": payload.inicio.isoformat(), "fin": payload.fin.isoformat(),
        "largo": payload.largo, "superposicion": payload.superposicion,
        "id_mdl": payload.id_mdl, "id_pp": payload.id_pp, "id_ss": payload.id_ss,
        "idiomas": sorted(payload.idiomas or []), "params_mi": payload.params_mi,
    }
    # Sólo con filtro: así las series de antes de `foros` siguen teniendo la misma
    # configuración, y completar sus ventanas no da 409.
    if payload.foros:
        config["foros"] = sorted(payload.foros)
    return config


def _runs_de_series(db: Session) -> list:
    return [r for r in crud.listar_runs(db) if isinstance((r.params_r or {}).get("serie"), dict)]


@router.post("/series", status_code=201)
def crear_serie(payload: SerieIn, db: Session = Depends(_get_db)):
    """Crea una instancia del modelo y una tarea de entrenamiento por ventana.

    Es idempotente: una ventana que ya tiene su tarea se saltea, así que se puede
    crear primero sólo la primera (`solo_primera`) y después el resto con la misma
    llamada. Si ya hay una serie con ese nombre y otra configuración, contesta 409.
    """
    modelo = db.get(Model, payload.id_mdl)
    if modelo is None:
        raise HTTPException(status_code=404, detail=f"Modelo {payload.id_mdl} no encontrado")
    if modelo.params_mdl:
        try:
            jsonschema.validate(instance=payload.params_mi, schema=modelo.params_mdl)
        except jsonschema.exceptions.ValidationError as ve:
            raise HTTPException(status_code=400, detail=f"Error de validación en parámetros: {ve.message}")
    _validar_foros(db, payload.foros)

    ventanas = _ventanas(payload)
    config = _config_de_serie(payload)
    slug = _slug(payload.nombre)

    existentes: dict[int, Any] = {}
    for run in _runs_de_series(db):
        serie = run.params_r["serie"]
        if _slug(str(serie.get("nombre", ""))) != slug:
            continue
        if serie.get("config") != config:
            raise HTTPException(
                status_code=409,
                detail=f"Ya hay una serie «{serie.get('nombre')}» con otra configuración (fechas, ventanas, "
                       "modelo, parámetros, pipeline, snapshot, idiomas o foros). Usá otro nombre.",
            )
        existentes[int(serie["ventana"])] = run

    instancias = {i.name_mi: i for i in db.query(ModelInstance).filter(ModelInstance.name_mi.like(f"serie-{slug}-v%"))}
    pedidas = ventanas[:1] if payload.solo_primera else ventanas
    resultado = []
    try:
        for n, (desde, hasta) in enumerate(pedidas, start=1):
            if n in existentes:
                resultado.append({"ventana": n, "id_r": existentes[n].id_r, "estado": "ya existía"})
                continue
            nombre_mi = f"serie-{slug}-v{n:02d}"
            instancia = instancias.get(nombre_mi)
            if instancia is None:
                instancia = crud.crear_model_instance(db, payload.id_mdl, nombre_mi, payload.params_mi)
            elif instancia.training_run_1 is not None:
                raise HTTPException(
                    status_code=409,
                    detail=f"La instancia {nombre_mi} ya tiene un entrenamiento que no es de esta serie.",
                )
            params_r: dict[str, Any] = {
                "fecha_inicio": desde.isoformat(),
                "fecha_fin": hasta.isoformat(),
                "serie": {
                    "nombre": payload.nombre, "ventana": n, "ventanas": len(ventanas),
                    "largo": payload.largo, "superposicion": payload.superposicion, "config": config,
                },
            }
            if payload.idiomas:
                params_r["idiomas"] = list(payload.idiomas)
            if payload.foros:
                params_r["foros"] = sorted(payload.foros)
            run = crud.crear_run(
                db,
                id_pp=payload.id_pp,
                id_mi=instancia.id_mi,
                id_ss=payload.id_ss,
                desc_r=(f"Serie {payload.nombre} · V{n:02d} · {_fecha_corta(desde)} al {_fecha_corta(hasta)} "
                        f"{hasta.year} · {modelo.name_mdl}"),
                params_r=params_r,
                is_training_r=bool(modelo.trainable_mdl),
                for_cluster=payload.cluster,
            )
            resultado.append({"ventana": n, "id_r": run.id_r, "estado": "creada"})
        db.commit()
    except HTTPException:
        db.rollback()
        raise
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(e))
    return {
        "nombre": payload.nombre,
        "ventanas": len(ventanas),
        "creadas": sum(1 for r in resultado if r["estado"] == "creada"),
        "tareas": resultado,
        "faltan": len(ventanas) - len(pedidas) if payload.solo_primera else 0,
    }


@router.get("/series")
def listar_series(db: Session = Depends(_get_db)):
    """Las series creadas desde la pestaña, con sus tareas y el estado de cada una."""
    series: dict[str, dict[str, Any]] = {}
    for run in _runs_de_series(db):
        serie = run.params_r["serie"]
        nombre = str(serie.get("nombre"))
        datos = series.setdefault(nombre, {
            "nombre": nombre,
            "ventanas_total": serie.get("ventanas"),
            "largo": serie.get("largo"),
            "superposicion": serie.get("superposicion"),
            "config": serie.get("config"),
            "modelo": None,
            "cluster": crud.es_run_de_cluster(run),
            "tareas": [],
        })
        mi = run.model_instance_1
        datos["modelo"] = datos["modelo"] or (mi.model_1.name_mdl if mi and mi.model_1 else None)
        datos["tareas"].append({
            "ventana": serie.get("ventana"),
            "id_r": run.id_r,
            "desde": run.params_r.get("fecha_inicio"),
            "hasta": run.params_r.get("fecha_fin"),
            "status_r": run.status_r,
            "topic_qtty_r": run.topic_qtty_r,
            "cluster": crud.es_run_de_cluster(run),
        })
    salida = []
    for datos in series.values():
        datos["tareas"].sort(key=lambda t: t["ventana"] or 0)
        estados: dict[str, int] = {}
        for t in datos["tareas"]:
            estados[t["status_r"]] = estados.get(t["status_r"], 0) + 1
        datos["estados"] = estados
        datos["terminadas"] = estados.get("FINISHED", 0)
        salida.append(datos)
    salida.sort(key=lambda s: -max(t["id_r"] for t in s["tareas"]))
    return salida


# ── Análisis ─────────────────────────────────────────────────────────────────

class EvolucionIn(BaseModel):
    """Qué serie analizar y con qué parámetros."""

    runs: list[int] = Field(min_length=2, max_length=MAX_VENTANAS, description="ids de los runs de la serie")
    metodo: Literal["palabras", "combinado"] = "palabras"
    umbral: float = Field(0.30, gt=0.0, le=1.0, description="puntaje mínimo para dar dos tópicos por el mismo tema")
    salto: int = Field(1, ge=0, le=3, description="ventanas que un tema puede faltar y seguir siendo el mismo")
    filtrar_ruido: bool = True
    modo_corrientes: Literal["conectadas", "mutuas"] = Field(
        "conectadas", description="qué vínculos arman las corrientes y los eventos: todos o solo los mejores pares mutuos",
    )

    @field_validator("runs")
    @classmethod
    def _sin_repetidos(cls, runs: list[int]) -> list[int]:
        if len(set(runs)) != len(runs):
            raise ValueError("Hay runs repetidos en la serie.")
        return runs


@router.post("/analizar")
def analizar_serie(payload: EvolucionIn, db: Session = Depends(_get_db)):
    """Vincula los tópicos de los runs de la serie y devuelve el reporte: ventanas,
    corrientes (con su volumen, palabras y desglose por red y por foro por ventana),
    eventos, vínculos, advertencias y, si las ventanas se superponen, la
    comparación con la misma serie sin superposición."""
    try:
        from lib.topic_evolution.reporte import armar_reporte
    except ImportError as e:
        raise _faltan_dependencias(e)
    try:
        return armar_reporte(
            db, payload.runs, payload.metodo, payload.umbral, payload.salto,
            payload.filtrar_ruido,
            modo_corrientes=payload.modo_corrientes,
        )
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
