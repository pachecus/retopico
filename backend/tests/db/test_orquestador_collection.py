"""El orquestador de recolección (`orchestrators/collection/main.py`) contra la base de
prueba, con la fuente simulada.

`ciclo()` se corre de verdad: toma el schedule de la base, lo pasa a RUNNING,
despacha al recolector de su red y lo cierra según cómo termine. El recolector es uno
falso (para probar las tres salidas del contrato) o el de ForoBolso con la API de
NodeBB simulada (para la corrida entera).

`schedule` no viaja con el corpus: los únicos de la base de prueba son los que
crean los tests, así que el orquestador no se encuentra con otros.
"""

import importlib.util
from datetime import datetime, time, timedelta
from pathlib import Path

import pytest

from conftest import nombre_unico
from fuente_nodebb import ID_FOROBOLSO, FuenteFalsa, foro_de_prueba, mensajes_del_foro, post  # noqa: F401
from lib.db_manager import crud
from lib.db_manager.models import Schedule

pytestmark = pytest.mark.db


@pytest.fixture(scope="module")
def orquestador(engine):
    ruta = Path(__file__).resolve().parents[2] / "orchestrators" / "collection" / "main.py"
    spec = importlib.util.spec_from_file_location("orquestador_collection", ruta)
    modulo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modulo)
    return modulo


def _ventana_que_ya_empezo():
    """Una ventana que arrancó hace un minuto. La franja dura dos horas y no puede
    cruzar la medianoche ni empezar antes del reset de las 00:30."""
    ahora = datetime.now()
    if not time(0, 35) <= ahora.time() <= time(21, 55):
        pytest.skip("A esta hora no entra una franja de dos horas que ya haya empezado")
    return (ahora - timedelta(minutes=1)).time().replace(second=0, microsecond=0)


@pytest.fixture
def schedule(engine):
    """Un schedule de ForoBolso habilitado y dentro de su franja. Se borra al terminar."""
    from lib.db_manager.database import SessionLocal

    creados = []

    def crear(ventana=None, estado=None):
        with SessionLocal() as sesion:
            nuevo = crud.crear_schedule(sesion, ID_FOROBOLSO, nombre_unico("forobolso"), True,
                                        ventana or _ventana_que_ya_empezo(), estado)
            sesion.commit()
            creados.append(nuevo.id_schedule)
            return nuevo.id_schedule
    yield crear
    with SessionLocal() as sesion:
        for id_schedule in creados:
            sesion.query(Schedule).filter(Schedule.id_schedule == id_schedule).delete()
        sesion.commit()


def _estado(id_schedule):
    from lib.db_manager.database import SessionLocal

    with SessionLocal() as sesion:
        return sesion.get(Schedule, id_schedule).status_s


@pytest.fixture
def recolector_falso(monkeypatch, orquestador):
    """Reemplaza al recolector de la red por uno que hace lo que se le pida."""
    llamadas = []

    def armar(comportamiento=None):
        def recolector(session, id_sm, log, plazo):
            llamadas.append({"id_sm": id_sm, "plazo": plazo})
            if comportamiento:
                comportamiento(session)
        monkeypatch.setattr(orquestador.collectors, "obtener", lambda red: recolector)
        return llamadas
    return armar


# ── Las tres salidas del contrato ────────────────────────────────────────────

def test_un_recolector_que_vuelve_cierra_en_finished(orquestador, schedule, recolector_falso):
    id_schedule = schedule()
    llamadas = recolector_falso()
    orquestador.ciclo()

    assert _estado(id_schedule) == "FINISHED"
    assert [ll["id_sm"] for ll in llamadas] == [ID_FOROBOLSO]
    # El plazo es la ventana de hoy más la franja.
    from lib.db_manager.database import SessionLocal
    with SessionLocal() as sesion:
        ventana = sesion.get(Schedule, id_schedule).window_start_time_s
    assert llamadas[0]["plazo"] == datetime.combine(datetime.now().date(), ventana) + crud.MAX_EXECUTION_TIME


def test_un_corte_por_cuota_o_plazo_cierra_en_interrupted(orquestador, schedule, recolector_falso):
    from lib.collectors.base import CuotaAgotada

    id_schedule = schedule()
    recolector_falso(lambda s: (_ for _ in ()).throw(CuotaAgotada("sin cuota")))
    orquestador.ciclo()
    assert _estado(id_schedule) == "INTERRUPTED"


def test_cualquier_otro_error_cierra_en_error_sin_tirar_el_ciclo(orquestador, schedule, recolector_falso):
    id_schedule = schedule()
    recolector_falso(lambda s: (_ for _ in ()).throw(ValueError("se rompió")))
    orquestador.ciclo()
    assert _estado(id_schedule) == "ERROR"
    from lib.db_manager.database import SessionLocal
    with SessionLocal() as sesion:
        crud.reactivar_todos(sesion)
        sesion.commit()


def test_cierra_aunque_el_recolector_deje_la_transaccion_rota(orquestador, schedule, recolector_falso):
    """Sin el rollback de `_cerrar`, el UPDATE del cierre fallaría y el schedule
    quedaría en RUNNING: al arrancar, eso dispara la parada total."""
    from sqlalchemy import text

    def romper(session):
        session.execute(text("SELECT * FROM tabla_que_no_existe"))

    id_schedule = schedule()
    recolector_falso(romper)
    orquestador.ciclo()
    assert _estado(id_schedule) == "ERROR"
    from lib.db_manager.database import SessionLocal
    with SessionLocal() as sesion:
        crud.reactivar_todos(sesion)
        sesion.commit()


def test_fuera_de_su_franja_no_se_toca(orquestador, schedule, recolector_falso):
    """Una franja que ya venció hoy (o, si no hay lugar, una que todavía no empezó)."""
    ahora = datetime.now()
    vencida = (ahora - timedelta(hours=3)).time().replace(second=0, microsecond=0)
    futura = (ahora + timedelta(hours=3)).time().replace(second=0, microsecond=0)
    if ahora.hour >= 3 and vencida >= time(0, 35):
        ventana = vencida
    elif time(0, 35) <= futura <= time(21, 55):
        ventana = futura
    else:
        pytest.skip("No hay una franja válida fuera de la hora actual")
    id_schedule = schedule(ventana=ventana)
    llamadas = recolector_falso()
    orquestador.ciclo()
    assert _estado(id_schedule) == "READY" and llamadas == []


# ── La corrida entera, con la fuente simulada ────────────────────────────────

def test_el_ciclo_corre_el_recolector_real_y_guarda_los_mensajes(orquestador, schedule, foro_de_prueba,
                                                              monkeypatch, session):
    id_f, categoria = foro_de_prueba
    FuenteFalsa(categoria, "Categoría de prueba", {"901": [
        post("<p>Qué partidazo el de anoche, ganamos sobre la hora</p>", 2026, 3, 1, 12),
        post("<p>Tremendo &amp; merecido</p>", 2026, 3, 1, 13),
    ]}).conectar(monkeypatch)
    id_schedule = schedule()

    orquestador.ciclo()

    assert _estado(id_schedule) == "FINISHED"
    assert [t for t, _, _ in mensajes_del_foro(session, id_f)] == [
        "Qué partidazo el de anoche, ganamos sobre la hora", "Tremendo & merecido"]


# ── El arranque, con una corrida colgada ─────────────────────────────────────

class _Salir(Exception):
    """Para cortar el `while True` de `main()` después del primer ciclo."""


def test_al_arrancar_con_un_running_para_todo_hasta_que_lo_reactiven(orquestador, schedule, monkeypatch):
    from lib.db_manager.database import SessionLocal
    from lib.joblog import ultimo_diagnostico

    colgado = schedule(estado="RUNNING")
    otro = schedule()
    vistos = {}

    def esperar(segundos):
        # Mientras está detenido: todo quedó en ERROR. Alguien reactiva desde el frontend.
        if "detenido" not in vistos:
            vistos["detenido"] = {id_s: _estado(id_s) for id_s in (colgado, otro)}
            with SessionLocal() as sesion:
                crud.reactivar_todos(sesion)
                sesion.commit()
            return
        raise _Salir  # ya retomó el ciclo: suficiente

    ciclos = []
    monkeypatch.setattr(orquestador.time, "sleep", esperar)
    monkeypatch.setattr(orquestador, "ciclo", lambda: ciclos.append(1))

    with pytest.raises(_Salir):
        orquestador.main()

    assert vistos["detenido"] == {colgado: "ERROR", otro: "ERROR"}
    assert ciclos == [1]  # después de la reactivación, retoma
    reporte = ultimo_diagnostico()
    assert reporte["motivo"] == "corrida colgada al arrancar"
    assert any(str(colgado) in str(c) for c in reporte["colgados"])
