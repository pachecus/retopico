"""Configuración común de los tests.

La regla más importante vive acá: **los tests nunca corren contra la base
real**. `pytest_configure` corta la corrida entera si las variables de conexión
no apuntan a la base de prueba (`mariadb_test`, ver docker-compose.test.yml), y
eso pasa antes de que cualquier test importe `lib.db_manager.database`, que arma
el engine al importarse.
"""

import os
import shutil
import uuid
from contextlib import contextmanager
from pathlib import Path

import pytest

BASE_DE_PRUEBA = {"DB_HOST": "db_test", "DB_NAME": "social_media_test"}

# El snapshot que carga backend/tests/preparar_base.sh: el corte de 2019.
ID_SNAPSHOT_2019 = 7


def pytest_configure(config):
    distintas = {
        clave: os.getenv(clave)
        for clave, esperado in BASE_DE_PRUEBA.items()
        if os.getenv(clave) != esperado
    }
    if distintas:
        pytest.exit(
            "Los tests sólo corren contra la base de prueba, y la conexión apunta "
            f"a otro lado ({distintas}). Corrélos con "
            "`docker compose -f docker-compose.test.yml run --rm tests` "
            "(ver backend/tests/README.md).",
            returncode=4,
        )


def modulos_de_la_api() -> list:
    """Los módulos de `backend/api` ya importados: `main` y lo que `main` incluye.

    Los tests que necesitan algo interno de la API (una constante para reemplazar,
    un ayudante privado) lo buscan acá en vez de nombrar el archivo donde vive."""
    import sys

    import main

    raiz = Path(main.__file__).resolve().parent
    modulos = []
    for modulo in list(sys.modules.values()):
        archivo = getattr(modulo, "__file__", None)
        if not archivo:
            continue
        ruta = Path(archivo).resolve()
        if ruta.is_relative_to(raiz) and "lib" not in ruta.relative_to(raiz).parts:
            modulos.append(modulo)
    return modulos


def de_la_api(nombre: str):
    """El objeto `nombre` de la API, viva en el módulo que viva."""
    for modulo in modulos_de_la_api():
        if hasattr(modulo, nombre):
            return getattr(modulo, nombre)
    raise AttributeError(f"Ningún módulo de la API tiene {nombre!r}")


def parchear_en_la_api(monkeypatch, nombre: str, valor) -> None:
    """Reemplaza `nombre` en cada módulo de la API que lo tenga a mano."""
    modulos = [m for m in modulos_de_la_api() if hasattr(m, nombre)]
    assert modulos, f"Ningún módulo de la API tiene {nombre!r}"
    for modulo in modulos:
        monkeypatch.setattr(modulo, nombre, valor)


def nombre_unico(prefijo: str = "test") -> str:
    """Un nombre que no choca con nada de la base ni con otra corrida."""
    return f"{prefijo}_{uuid.uuid4().hex[:8]}"


# ── Ejecutores del cluster ────────────────────────────────────────────────────
#
# `cluster_preprocessing` y `cluster_modeling` no son paquetes: sus módulos se
# importan a secas (`import config`) y los dos tienen `config.py`, `csv_io.py` y
# `main.py`. Para que no se pisen, cada test importa los de su carpeta en limpio.

ORQUESTADORES = Path(__file__).resolve().parents[1] / "orchestrators"
EJECUTORES = ORQUESTADORES / "cluster"
_MODULOS_DE_EJECUTOR = ("config", "csv_io", "main", "nombres")


@contextmanager
def modulos_de(carpeta: str):
    """Los módulos de `orchestrators/cluster/<carpeta>`, importados como los ve su `main.py`."""
    import importlib
    import sys
    from types import SimpleNamespace

    previos = {n: sys.modules.pop(n) for n in _MODULOS_DE_EJECUTOR if n in sys.modules}
    sys.path.insert(0, str(EJECUTORES / carpeta))
    try:
        yield SimpleNamespace(**{
            n: importlib.import_module(n) for n in _MODULOS_DE_EJECUTOR
            if (EJECUTORES / carpeta / f"{n}.py").is_file()
        })
    finally:
        sys.path.remove(str(EJECUTORES / carpeta))
        for n in _MODULOS_DE_EJECUTOR:
            sys.modules.pop(n, None)
        sys.modules.update(previos)


def correr_script(carpeta: str, *args):
    """Corre `orchestrators/cluster/<carpeta>/main.py` como en el cluster, en otro proceso."""
    import subprocess
    import sys

    return subprocess.run(
        [sys.executable, str(EJECUTORES / carpeta / "main.py"), *map(str, args)],
        capture_output=True, text=True, encoding="utf-8", timeout=300,
    )


@pytest.fixture
def cluster_preprocessing():
    with modulos_de("cluster_preprocessing") as modulos:
        yield modulos


@pytest.fixture
def cluster_modeling():
    with modulos_de("cluster_modeling") as modulos:
        yield modulos


# ── Base de prueba ───────────────────────────────────────────────────────────

@pytest.fixture(scope="session")
def engine():
    from lib.db_manager.database import engine as engine_db

    # Segunda guarda, sobre el engine ya armado y no sobre las variables.
    assert engine_db.url.host == BASE_DE_PRUEBA["DB_HOST"]
    assert engine_db.url.database == BASE_DE_PRUEBA["DB_NAME"]
    return engine_db


@pytest.fixture
def session(engine):
    """Una sesión que se descarta al terminar: lo que el test no commitea no queda."""
    from lib.db_manager.database import SessionLocal

    sesion = SessionLocal()
    try:
        yield sesion
    finally:
        sesion.rollback()
        sesion.close()


@pytest.fixture(scope="session")
def snapshot_2019(engine):
    """El snapshot cargado, o se saltea todo lo que lo necesita."""
    from lib.db_manager.database import SessionLocal
    from lib.db_manager.models import Snapshot

    with SessionLocal() as sesion:
        snap = sesion.get(Snapshot, ID_SNAPSHOT_2019)
        if snap is None:
            pytest.skip("La base de prueba no tiene el snapshot 2019: "
                        "corré backend/tests/preparar_base.sh")
        sesion.expunge(snap)
        return snap


# ── API ──────────────────────────────────────────────────────────────────────

@pytest.fixture(scope="session")
def client(engine):
    from fastapi.testclient import TestClient

    from main import app

    with TestClient(app) as cliente:
        yield cliente


@pytest.fixture(scope="session")
def dia_chico(client, snapshot_2019):
    """Los mensajes de un foro en un día del snapshot: algo real pero que corre rápido.

    Un día entero del 2019 son unos 3.000 mensajes; con un solo foro quedan
    entre 50 y 600. `cantidad_dia` es el día entero, sin el filtro de foro.
    """
    fecha = "2019-03-01"
    dia = {"fecha_inicio": fecha, "fecha_fin": fecha, "id_ss": snapshot_2019.id_ss}
    for foro in client.get("/collection/foros").json():
        cantidad = client.get("/mensajes/conteo", params={**dia, "foros": [foro["id_f"]]}).json()["cantidad"]
        if 50 <= cantidad <= 600:
            return {
                "fecha": fecha, "foros": [foro["id_f"]], "cantidad": cantidad,
                "cantidad_dia": client.get("/mensajes/conteo", params=dia).json()["cantidad"],
            }
    pytest.skip(f"Ningún foro tiene entre 50 y 600 mensajes el {fecha}")


def params_de_dia(dia: dict) -> dict:
    """El `params_r` de un run sobre `dia_chico`."""
    return {"fecha_inicio": dia["fecha"], "fecha_fin": dia["fecha"], "foros": dia["foros"]}


def _crear(client, ruta, payload, clave):
    respuesta = client.post(ruta, json=payload)
    assert respuesta.status_code == 201, respuesta.text
    return respuesta.json()[clave]


@pytest.fixture(scope="session")
def pipeline_limpieza(client):
    """Un pipeline de dos pasos: limpieza en minúsculas y stopwords en español."""
    modulos = {m["name_p"]: m["id_p"] for m in client.get("/preprocessing/modules").json()}
    id_pp = _crear(client, "/preprocessing/pipelines",
                   {"name_pp": nombre_unico("pipeline"), "desc_pp": "Creado por los tests"}, "id_pp")
    secuencia = [modulos["Limpieza de ruido superficial (etiquetado + minúsculas)"],
                 modulos["Eliminación de stopwords (español)"]]
    respuesta = client.put(f"/preprocessing/pipelines/{id_pp}/sequence", json={"secuencia": secuencia})
    assert respuesta.status_code == 200, respuesta.text
    return id_pp


@pytest.fixture(scope="session")
def id_modelo_lda(client):
    return next(m["id_mdl"] for m in client.get("/models").json() if m["name_mdl"] == "LDA")


PARAMS_LDA = {"unidad": "mensaje", "num_topics": 3, "max_iter": 10, "learning_method": "batch",
              "min_df": 2, "max_df": 0.95, "top_n_words": 10}


@pytest.fixture(scope="session")
def instancia_lda(client, id_modelo_lda):
    return _crear(client, "/model-instances",
                  {"id_mdl": id_modelo_lda, "name_mi": nombre_unico("lda"), "params_mi": PARAMS_LDA},
                  "id_mi")


@pytest.fixture(scope="session")
def orquestador(engine):
    """`orchestrators/processing/main.py`, importado con otro nombre: `main` es la API."""
    import importlib.util
    from pathlib import Path

    ruta = Path(__file__).resolve().parents[1] / "orchestrators" / "processing" / "main.py"
    spec = importlib.util.spec_from_file_location("orquestador_processing", ruta)
    modulo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(modulo)
    return modulo


@pytest.fixture(scope="session")
def correr_evaluaciones(orquestador):
    """Corre la cola de evaluaciones como el orquestador, hasta vaciarla."""
    from lib.db_manager import crud
    from lib.db_manager.database import SessionLocal

    def correr():
        with SessionLocal() as sesion:
            while (ev := crud.next_evaluation(sesion)) is not None:
                orquestador._evaluation_cycle(ev, sesion)
    return correr


@pytest.fixture(scope="session")
def run_terminado(client, orquestador, correr_evaluaciones, snapshot_2019, dia_chico,
                  pipeline_limpieza, instancia_lda):
    """Un run de LDA corrido de punta a punta con el orquestador real, y evaluado.

    Se llama a `ejecutar` y no a `ciclo()`: `ciclo()` toma el próximo run en
    READY, y otros tests dejan runs en la cola.
    """
    from lib.db_manager import crud
    from lib.db_manager.database import SessionLocal
    from lib.joblog import JobLog, nombre_corrida_run

    id_r = _crear(client, "/runs", {
        "id_pp": pipeline_limpieza, "id_mi": instancia_lda, "id_ss": snapshot_2019.id_ss,
        "is_training_r": True, "desc_r": "Run de punta a punta de los tests",
        "params_r": params_de_dia(dia_chico),
    }, "id_r")
    # Fuera de la cola: si no, otro test que espera READY se lo podría encontrar.
    with SessionLocal() as sesion:
        run = crud.obtener_run(sesion, id_r)
        log = JobLog("processing", nombre_corrida_run(id_r), job=f"run:{id_r}")
        crud.iniciar_run(sesion, id_r)
        sesion.commit()
        log.info("start", corrida=run.desc_r)
        orquestador.ejecutar(run, log, sesion)
        crud.cerrar_run(sesion, id_r, "FINISHED")
        sesion.commit()
        log.info("end", status="FINISHED", secs=log.segundos)

    # Cerrar en FINISHED ya encoló todos los métodos (`crud.cerrar_run`): se
    # corren como lo haría el orquestador, que las toma antes que los runs.
    metodos = {m["name_em"]: m["id_em"] for m in client.get("/evaluation-methods").json()}
    correr_evaluaciones()

    return {"id_r": id_r, "id_pp": pipeline_limpieza, "id_mi": instancia_lda,
            "metodos": metodos, **dia_chico}


@pytest.fixture(scope="session")
def otro_run(client, orquestador, correr_evaluaciones, run_terminado, snapshot_2019, id_modelo_lda):
    """Un segundo run de LDA sobre los mismos mensajes que `run_terminado`, con otra
    instancia: lo mínimo para tener dos runs con tópicos que analizar."""
    from lib.db_manager import crud
    from lib.db_manager.database import SessionLocal
    from lib.joblog import JobLog, nombre_corrida_run

    id_mi = client.post("/model-instances", json={"id_mdl": id_modelo_lda, "name_mi": nombre_unico("lda_evolucion"),
                                                  "params_mi": PARAMS_LDA}).json()["id_mi"]
    id_r = client.post("/runs", json={
        "id_pp": run_terminado["id_pp"], "id_mi": id_mi, "id_ss": snapshot_2019.id_ss, "is_training_r": True,
        "desc_r": "Segundo run para analizar la evolución", "params_r": params_de_dia(run_terminado),
    }).json()["id_r"]
    with SessionLocal() as sesion:
        run = crud.obtener_run(sesion, id_r)
        log = JobLog("processing", nombre_corrida_run(id_r), job=f"run:{id_r}")
        crud.iniciar_run(sesion, id_r)
        sesion.commit()
        orquestador.ejecutar(run, log, sesion)
        crud.cerrar_run(sesion, id_r, "FINISHED")
        sesion.commit()
    correr_evaluaciones()       # cerrar en FINISHED las encola: que no queden para otros tests
    return id_r


@pytest.fixture(autouse=True, scope="session")
def encoders_de_evaluacion():
    """Los métodos `topic_embedding_*` embeben con un encoder falso (`dobles.py`).

    Los de verdad bajan un modelo de HuggingFace, y los tests corren sin red
    (`HF_HUB_OFFLINE=1`): sin esto, esas dos evaluaciones cierran en ERROR. El
    método guarda un encoder por modelo en `_encoders` y lo reutiliza: se le deja
    el falso ya puesto, con el nombre de cada modelo.
    """
    from dobles import EncoderFalso
    from lib.evaluation.methods import topic_embedding

    previos = dict(topic_embedding._encoders)
    for nombre in (topic_embedding.MINILM, topic_embedding.MPNET):
        topic_embedding._encoders[nombre] = EncoderFalso(nombre=nombre)
    yield
    topic_embedding._encoders.clear()
    topic_embedding._encoders.update(previos)


@pytest.fixture(autouse=True)
def catalogo_de_prompts(tmp_path, monkeypatch):
    """Los prompts del LLM se leen y escriben en una copia del catálogo.

    El catálogo real está en lib/prompts_llm/catalogo/ y no se versiona: un test
    que crea o borra un prompt no tiene que tocarlo.
    """
    from lib import prompts_llm

    copia = tmp_path / "catalogo"
    if prompts_llm.CATALOGO.is_dir():
        shutil.copytree(prompts_llm.CATALOGO, copia)
    else:
        copia.mkdir()
    monkeypatch.setattr(prompts_llm, "CATALOGO", copia)
    return copia
