"""Endpoints de /runs: la cola, las evaluaciones, la ficha y lo del cluster."""

import csv
import io
import json

import pytest
import yaml

from conftest import nombre_unico, params_de_dia

pytestmark = pytest.mark.db


@pytest.fixture
def run_en_cola(client, pipeline_limpieza, snapshot_2019):
    """Un run de sólo preprocesamiento en READY. Se borra al terminar."""
    respuesta = client.post("/runs", json={"id_pp": pipeline_limpieza, "id_ss": snapshot_2019.id_ss,
                                           "desc_r": "Run en cola de los tests"})
    assert respuesta.status_code == 201, respuesta.text
    id_r = respuesta.json()["id_r"]
    yield id_r
    client.post(f"/runs/{id_r}/interrupt")
    client.delete(f"/runs/{id_r}")


@pytest.fixture
def pipeline_sin_procesar(client):
    """Un pipeline nuevo, que no procesó nada: el YAML del cluster lo tiene que llevar."""
    modulos = {m["name_p"]: m["id_p"] for m in client.get("/preprocessing/modules").json()}
    id_pp = client.post("/preprocessing/pipelines", json={"name_pp": nombre_unico("cluster")}).json()["id_pp"]
    client.put(f"/preprocessing/pipelines/{id_pp}/sequence", json={"secuencia": [
        modulos["Limpieza de ruido superficial"], modulos["Eliminación de stopwords (español)"]]})
    yield id_pp
    client.delete(f"/preprocessing/pipelines/{id_pp}")


def _run_de_cluster(client, id_pp, id_ss, dia):
    respuesta = client.post("/runs", json={
        "id_pp": id_pp, "id_ss": id_ss, "for_cluster": True, "params_r": params_de_dia(dia)})
    assert respuesta.status_code == 201, respuesta.text
    return respuesta.json()["id_r"]


@pytest.fixture
def run_de_cluster(client, pipeline_sin_procesar, snapshot_2019, dia_chico):
    id_r = _run_de_cluster(client, pipeline_sin_procesar, snapshot_2019.id_ss, dia_chico)
    yield id_r
    client.delete(f"/runs/{id_r}")


# ── La cola ──────────────────────────────────────────────────────────────────

def test_run_nuevo_nace_en_ready_y_a_nombre_del_usuario(client, run_en_cola):
    run = client.get(f"/runs/{run_en_cola}").json()
    assert run["status_r"] == "READY"
    assert run["tipo"] == "preprocesamiento"
    assert run["usuario"] == "tests"
    assert run_en_cola in {r["id_r"] for r in client.get("/runs").json()}


def test_run_de_cluster_nace_interrumpido_y_marcado(client, run_de_cluster):
    run = client.get(f"/runs/{run_de_cluster}").json()
    assert run["status_r"] == "INTERRUPTED"
    assert run["params_r"]["cluster"] is True


def test_interrumpir_reintentar_y_borrar(client, run_en_cola):
    assert client.post(f"/runs/{run_en_cola}/interrupt").status_code == 200
    assert client.post(f"/runs/{run_en_cola}/interrupt").status_code == 409
    assert client.post(f"/runs/{run_en_cola}/reintentar").status_code == 200
    assert client.get(f"/runs/{run_en_cola}").json()["status_r"] == "READY"
    # READY no se borra: primero se interrumpe.
    assert client.delete(f"/runs/{run_en_cola}").status_code == 409


def test_no_se_reintenta_un_run_en_cola(client, run_en_cola):
    assert client.post(f"/runs/{run_en_cola}/reintentar").status_code == 409


def test_run_inexistente_da_404(client):
    for metodo, ruta in [("get", "/runs/999999"), ("post", "/runs/999999/interrupt"),
                         ("post", "/runs/999999/reintentar"), ("delete", "/runs/999999"),
                         ("get", "/runs/999999/evaluations"), ("get", "/runs/999999/cobertura"),
                         ("get", "/runs/999999/exportar/csv"), ("get", "/runs/999999/exportar/yaml"),
                         ("get", "/runs/999999/exportar/textos"), ("get", "/runs/999999/exportar/ficha"),
                         ("get", "/runs/999999/log"), ("get", "/runs/999999/progress")]:
        assert getattr(client, metodo)(ruta).status_code == 404, ruta


@pytest.mark.parametrize("params_r, motivo", [
    ({"foros": []}, "vacío"),
    ({"foros": ["3"]}, "lista de id_f"),
    ({"foros": [999999]}, "999999"),
    ({"prob_min": 2}, "prob_min"),
])
def test_run_con_filtros_invalidos_da_400(client, pipeline_limpieza, params_r, motivo):
    respuesta = client.post("/runs", json={"id_pp": pipeline_limpieza, "params_r": params_r})
    assert respuesta.status_code == 400
    assert motivo in respuesta.json()["detail"]


def test_run_con_pipeline_inexistente_da_400(client):
    assert client.post("/runs", json={"id_pp": 999999}).status_code == 400


def test_run_sin_arrancar_no_tiene_log(client, run_en_cola):
    assert client.get(f"/runs/{run_en_cola}/log").status_code == 404


# ── Lo que se lleva al cluster ───────────────────────────────────────────────

def test_csv_del_cluster_trae_los_mensajes_del_dia(client, run_de_cluster, dia_chico):
    respuesta = client.get(f"/runs/{run_de_cluster}/exportar/csv")
    assert respuesta.status_code == 200
    filas = list(csv.DictReader(io.StringIO(respuesta.text)))
    assert len(filas) == dia_chico["cantidad"]


def test_yaml_del_cluster_trae_el_pipeline_para_el_ejecutor(client, run_de_cluster):
    from lib.preprocessing.pipeline import from_file_steps

    respuesta = client.get(f"/runs/{run_de_cluster}/exportar/yaml")
    assert respuesta.status_code == 200
    config = yaml.safe_load(respuesta.text)
    assert config["run"]["id_r"] == run_de_cluster
    assert config["run"]["preprocesamiento_ya_aplicado"] is False
    # El YAML lo tiene que poder leer cluster_preprocessing tal cual.
    pasos = from_file_steps(config)
    assert [clave for clave, _ in pasos] == ["clean_noise", "delete_stopwords"]


@pytest.mark.lento
def test_yaml_del_cluster_no_lleva_pipeline_si_ya_esta_procesado(client, run_terminado, snapshot_2019, dia_chico):
    id_r = _run_de_cluster(client, run_terminado["id_pp"], snapshot_2019.id_ss, dia_chico)
    try:
        config = yaml.safe_load(client.get(f"/runs/{id_r}/exportar/yaml").text)
        assert config["run"]["preprocesamiento_ya_aplicado"] is True
        assert "pipeline" not in config
    finally:
        client.delete(f"/runs/{id_r}")


def test_cobertura_de_un_run_sin_procesar(client, run_de_cluster, dia_chico):
    cobertura = client.get(f"/runs/{run_de_cluster}/cobertura").json()
    assert cobertura["total"] == dia_chico["cantidad"]
    assert cobertura["faltan"] == cobertura["total"] - cobertura["ya_procesados"]


def test_importar_un_archivo_roto_da_400(client, run_de_cluster):
    for ruta in ("importar", "importar/modelo", "importar/modelo-entrenado"):
        respuesta = client.post(f"/runs/{run_de_cluster}/{ruta}",
                                files={"archivo": ("x.zip", b"esto no es un zip")})
        assert respuesta.status_code in (400, 409), (ruta, respuesta.text)


# ── Evaluaciones ─────────────────────────────────────────────────────────────

def test_metodos_de_evaluacion(client):
    nombres = {m["name_em"] for m in client.get("/evaluation-methods").json()}
    assert len(nombres) == 9


def test_no_se_evalua_un_run_sin_terminar(client, run_en_cola):
    id_em = client.get("/evaluation-methods").json()[0]["id_em"]
    respuesta = client.post(f"/runs/{run_en_cola}/evaluations", json={"id_em": id_em})
    assert respuesta.status_code == 400


@pytest.mark.lento
def test_no_se_repite_una_evaluacion_terminada_salvo_con_force(client, run_terminado, correr_evaluaciones):
    id_em = run_terminado["metodos"]["topic_diversity"]
    url = f"/runs/{run_terminado['id_r']}/evaluations"
    assert client.post(url, json={"id_em": id_em}).status_code == 409
    assert client.post(url, json={"id_em": 999999}).status_code == 404
    assert client.post(url, json={"id_em": id_em, "force": True}).status_code == 201
    # Se recalcula, para que los demás tests la sigan viendo FINISHED.
    correr_evaluaciones()
    estado = next(e["status_ev"] for e in client.get(url).json() if e["id_em"] == id_em)
    assert estado == "FINISHED"


@pytest.mark.lento
def test_evaluaciones_de_todos_los_runs(client, run_terminado):
    propias = [e for e in client.get("/evaluations").json() if e["id_r"] == run_terminado["id_r"]]
    assert {e["name_em"] for e in propias} == set(run_terminado["metodos"])


@pytest.mark.lento
def test_la_vista_de_conjunto_recorta_cada_resultado_igual_que_leyendolo_entero(client, run_terminado):
    """`/evaluations` recorta en la base `global` y `error` de cada resultado: tiene
    que dar lo mismo que leer el resultado entero y sacarlos con `.get`, también
    para los resultados NULL o sin esas claves."""
    from lib.db_manager import crud
    from lib.db_manager.database import SessionLocal

    with SessionLocal() as sesion:
        enteros = [
            {"id_r": ev.id_r, "id_em": ev.id_em, "name_em": ev.evaluation_method_1.name_em,
             "status_ev": ev.status_ev, "global": (ev.results_ev or {}).get("global"),
             "error": (ev.results_ev or {}).get("error")}
            for ev in crud.list_all_evaluations(sesion)
        ]
    assert enteros
    assert client.get("/evaluations").json() == json.loads(json.dumps(enteros))


# ── Ficha y runs importados ──────────────────────────────────────────────────

@pytest.fixture
def ficha(client, run_terminado):
    respuesta = client.get(f"/runs/{run_terminado['id_r']}/exportar/ficha")
    assert respuesta.status_code == 200, respuesta.text
    return respuesta.json()


@pytest.mark.lento
def test_la_ficha_describe_el_run(ficha, run_terminado):
    assert ficha["run"]["id_r"] == run_terminado["id_r"]
    assert ficha["author"] == "tests"
    assert ficha["model"]["name_mdl"] == "LDA"
    assert ficha["pipeline"]
    assert {e["name_em"] for e in ficha["evaluations"]} >= {"topic_diversity"}


@pytest.mark.lento
def test_no_se_importa_la_ficha_de_un_run_propio(client, ficha):
    respuesta = client.post("/runs-importados",
                            files={"archivo": ("f.json", json.dumps(ficha).encode())})
    assert respuesta.status_code == 409


@pytest.mark.lento
def test_importar_reimportar_y_borrar_una_ficha_ajena(client, ficha):
    ajena = {**ficha, "author": "otra persona", "run": {**ficha["run"], "id_r": 999_000_001}}
    archivo = {"archivo": ("f.json", json.dumps(ajena).encode())}

    primera = client.post("/runs-importados", files=archivo)
    assert primera.status_code == 201, primera.text
    id_ir = primera.json()["id_ir"]
    try:
        segunda = client.post("/runs-importados", files=archivo)
        assert segunda.status_code == 200 and segunda.json()["id_ir"] == id_ir

        detalle = client.get(f"/runs-importados/{id_ir}").json()
        assert detalle["author_ir"] == "otra persona"
        evaluaciones = client.get(f"/runs-importados/{id_ir}/evaluations").json()
        assert all(e["id_em"] is not None for e in evaluaciones)
        assert id_ir in {r["id_ir"] for r in client.get("/runs-importados").json()}
    finally:
        assert client.delete(f"/runs-importados/{id_ir}").status_code == 200
    assert client.get(f"/runs-importados/{id_ir}").status_code == 404


@pytest.mark.lento
def test_ficha_con_un_metodo_que_no_esta_en_el_catalogo_se_rechaza(client, ficha):
    rara = {**ficha, "author": "otra persona", "run": {**ficha["run"], "id_r": 999_000_002},
            "evaluations": [*ficha["evaluations"], {"name_em": "metodo_inventado", "results_ev": {}}]}
    respuesta = client.post("/runs-importados", files={"archivo": ("f.json", json.dumps(rara).encode())})
    assert respuesta.status_code == 409
    assert "metodo_inventado" in respuesta.json()["detail"]


def test_ficha_que_no_es_json_da_400(client):
    respuesta = client.post("/runs-importados", files={"archivo": ("f.json", b"{no es json")})
    assert respuesta.status_code == 400
