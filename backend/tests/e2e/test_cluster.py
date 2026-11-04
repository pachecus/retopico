"""El recorrido de una tarea del cluster, sin SLURM: lo mismo que encadena
`cluster/lanzar.sh`, con los dos ejecutores standalone de verdad.

    API exporta CSV + YAML → processing_standalone → POST /importar (CSV)
                           → modeling_standalone   → POST /importar/modelo (zip)
                                                   → POST /importar/modelo-entrenado

Y lo que promete el README: el cluster da lo mismo que la corrida local. Se
compara contra `run_terminado`, que corrió el orquestador local con los mismos
pasos, el mismo modelo y los mismos mensajes.
"""

import csv
import io
import json
import zipfile
from pathlib import Path

import pytest
import yaml

from conftest import PARAMS_LDA, correr_script, nombre_unico, params_de_dia

pytestmark = [pytest.mark.db, pytest.mark.lento]


def _zip(carpeta: Path, *nombres: str) -> bytes:
    """Como `python -m zipfile -c` en `cluster/modelo.sbatch`."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as zf:
        for nombre in nombres:
            zf.write(carpeta / nombre, nombre)
    return buffer.getvalue()


def _leer_csv(texto: str) -> list[dict]:
    return list(csv.DictReader(io.StringIO(texto)))


@pytest.fixture(scope="module")
def recorrido(client, tmp_path_factory, snapshot_2019, dia_chico, pipeline_limpieza, id_modelo_lda):
    """Corre la tarea del cluster paso a paso y guarda cada respuesta."""
    carpeta = tmp_path_factory.mktemp("cluster")
    pasos = [p["id_p"] for p in client.get(f"/preprocessing/pipelines/{pipeline_limpieza}").json()["pasos"]]
    id_pp = client.post("/preprocessing/pipelines", json={"name_pp": nombre_unico("cluster")}).json()["id_pp"]
    client.put(f"/preprocessing/pipelines/{id_pp}/sequence", json={"secuencia": pasos})
    id_mi = client.post("/model-instances", json={
        "id_mdl": id_modelo_lda, "name_mi": nombre_unico("lda_cluster"), "params_mi": PARAMS_LDA,
    }).json()["id_mi"]
    id_r = client.post("/runs", json={
        "id_pp": id_pp, "id_mi": id_mi, "id_ss": snapshot_2019.id_ss, "is_training_r": True,
        "for_cluster": True, "desc_r": "Tarea del cluster de los tests", "params_r": params_de_dia(dia_chico),
    }).json()["id_r"]
    r = {"id_r": id_r, "id_pp": id_pp, "id_mi": id_mi, "carpeta": carpeta}

    # 1. Lo que la tarjeta de la tarea manda bajar.
    entrada, config = carpeta / f"run_{id_r}_mensajes.csv", carpeta / f"run_{id_r}_config.yaml"
    entrada.write_bytes(client.get(f"/runs/{id_r}/exportar/csv").content)
    config.write_bytes(client.get(f"/runs/{id_r}/exportar/yaml").content)
    r["config"] = yaml.safe_load(config.read_text(encoding="utf-8"))

    # 2. Preprocesamiento en el "cluster".
    procesado = carpeta / f"run_{id_r}_procesado.csv"
    r["preprocesamiento"] = correr_script("processing_standalone", "--input", entrada, "--config", config,
                                          "--output", procesado)
    r["procesado"] = _leer_csv(procesado.read_text(encoding="utf-8"))

    # Antes de importar el CSV, el .zip del modelo no se acepta.
    r["modelo_antes_del_csv"] = client.post(f"/runs/{id_r}/importar/modelo",
                                            files={"archivo": ("x.zip", b"x")})

    # 3. Vuelve el CSV.
    r["import_csv"] = client.post(f"/runs/{id_r}/importar",
                                  files={"archivo": (procesado.name, procesado.read_bytes())})
    r["textos"] = _leer_csv(client.get(f"/runs/{id_r}/exportar/textos").text)

    # 4. El modelo en el "cluster", sobre el CSV procesado.
    salida = carpeta / f"run_{id_r}_modelo"
    r["modelado"] = correr_script("modeling_standalone", "--input", procesado, "--config", config,
                                  "--salida", salida)
    r["manifiesto"] = json.loads((salida / "manifest.json").read_text(encoding="utf-8"))

    # 5. Vuelven el resultado y el modelo entrenado.
    resultado = _zip(salida, "manifest.json", "topics.json", "assignments.csv")
    r["import_modelo"] = client.post(f"/runs/{id_r}/importar/modelo",
                                     files={"archivo": (f"run_{id_r}_modelo.zip", resultado)})
    r["import_modelo_otra_vez"] = client.post(f"/runs/{id_r}/importar/modelo",
                                              files={"archivo": (f"run_{id_r}_modelo.zip", resultado)})
    r["import_entrenado"] = client.post(
        f"/runs/{id_r}/importar/modelo-entrenado",
        files={"archivo": (f"run_{id_r}_modelo_entrenado.zip", _zip(salida, "manifest.json", "modelo.pkl"))})
    return r


# ── El recorrido ─────────────────────────────────────────────────────────────

def test_el_yaml_lleva_el_pipeline_y_el_modelo(recorrido):
    config = recorrido["config"]
    assert config["run"]["id_r"] == recorrido["id_r"]
    assert config["run"]["preprocesamiento_ya_aplicado"] is False
    assert config["modelo"]["nombre"] == "LDA" and config["modelo"]["entrenar"] is True
    assert config["modelo"]["params"] == PARAMS_LDA


def test_el_preprocesamiento_standalone_procesa_todo_el_csv(recorrido, dia_chico):
    proceso = recorrido["preprocesamiento"]
    assert proceso.returncode == 0, proceso.stdout + proceso.stderr
    assert len(recorrido["procesado"]) == dia_chico["cantidad"]


def test_el_modelo_no_se_importa_antes_que_el_csv(recorrido):
    respuesta = recorrido["modelo_antes_del_csv"]
    assert respuesta.status_code == 409
    assert "CSV procesado" in respuesta.json()["detail"]


def test_el_csv_procesado_se_importa_y_la_tarea_espera_el_modelo(recorrido, dia_chico):
    respuesta = recorrido["import_csv"]
    assert respuesta.status_code == 200, respuesta.text
    assert respuesta.json()["importados"] == dia_chico["cantidad"]
    assert respuesta.json()["status_r"] == "INTERRUPTED"


def test_los_textos_exportados_son_los_que_volvieron_del_cluster(recorrido):
    volvieron = {f["id_m"]: f["mensaje_procesado"] for f in recorrido["procesado"] if f["mensaje_procesado"]}
    exportados = {f["id_m"]: f["mensaje_procesado"] for f in recorrido["textos"]}
    assert exportados == volvieron


def test_el_modelo_standalone_entrena(recorrido):
    proceso = recorrido["modelado"]
    assert proceso.returncode == 0, proceso.stdout + proceso.stderr
    assert recorrido["manifiesto"]["run"]["id_r"] == recorrido["id_r"]
    assert recorrido["manifiesto"]["documentos"] == len(recorrido["textos"])


def test_el_resultado_cierra_la_tarea(client, recorrido):
    respuesta = recorrido["import_modelo"]
    assert respuesta.status_code == 200, respuesta.text
    assert respuesta.json()["status_r"] == "FINISHED"
    # Los 3 de LDA, más "Sin tópico" si algún mensaje quedó sin vocabulario.
    assert respuesta.json()["topicos"] == recorrido["manifiesto"]["topicos"]
    assert recorrido["manifiesto"]["topicos"] in (3, 4)
    run = client.get(f"/runs/{recorrido['id_r']}").json()
    assert run["status_r"] == "FINISHED"


def test_el_resultado_no_se_importa_dos_veces(recorrido):
    assert recorrido["import_modelo_otra_vez"].status_code == 409


def test_el_modelo_entrenado_queda_en_la_pc(client, recorrido):
    respuesta = recorrido["import_entrenado"]
    assert respuesta.status_code == 200, respuesta.text
    instancia = next(i for i in client.get("/model-instances").json() if i["id_mi"] == recorrido["id_mi"])
    assert instancia["entrenada_en_cluster"] is True
    assert instancia["modelo_en_pc"] == f"modelo_{recorrido['id_mi']}.pkl"
    assert client.get(f"/model-instances/{recorrido['id_mi']}/modelo-entrenado").status_code == 200


def test_la_tarea_del_cluster_se_evalua_como_una_local(client, recorrido, correr_evaluaciones):
    correr_evaluaciones()
    evaluaciones = client.get(f"/runs/{recorrido['id_r']}/evaluations").json()
    assert len(evaluaciones) == 7
    assert all(e["status_ev"] == "FINISHED" for e in evaluaciones), evaluaciones


# ── Lo que el import rechaza ─────────────────────────────────────────────────

def test_csv_de_otra_corrida_se_rechaza_por_el_nombre(client, recorrido):
    procesado = recorrido["carpeta"] / f"run_{recorrido['id_r']}_procesado.csv"
    respuesta = client.post(f"/runs/{recorrido['id_r']}/importar",
                            files={"archivo": ("run_999999_procesado.csv", procesado.read_bytes())})
    assert respuesta.status_code == 409


def test_csv_con_mensajes_fuera_de_la_corrida_se_rechaza(client, recorrido, run_terminado):
    # Un id_m de otro día no es de esta corrida.
    otro = client.get("/mensajes/muestreo", params={"fecha_inicio": "2019-07-01",
                                                    "fecha_fin": "2019-07-01", "cantidad": 1}).json()[0]
    contenido = f"id_m,mensaje_procesado\n{otro['id_m']},texto ajeno\n".encode()
    respuesta = client.post(f"/runs/{recorrido['id_r']}/importar", files={"archivo": ("x.csv", contenido)})
    assert respuesta.status_code == 409
    assert "no son de" in respuesta.json()["detail"]


def test_csv_sin_las_columnas_se_rechaza(client, recorrido):
    respuesta = client.post(f"/runs/{recorrido['id_r']}/importar",
                            files={"archivo": ("x.csv", b"id_m,mensaje\n1,hola\n")})
    assert respuesta.status_code == 400


def test_modelo_entrenado_de_otra_corrida_se_rechaza(client, recorrido, run_terminado):
    salida = recorrido["carpeta"] / f"run_{recorrido['id_r']}_modelo"
    respuesta = client.post(f"/runs/{run_terminado['id_r']}/importar/modelo-entrenado",
                            files={"archivo": ("m.zip", _zip(salida, "manifest.json", "modelo.pkl"))})
    assert respuesta.status_code == 409


def test_el_resultado_no_se_importa_en_una_corrida_local(client, recorrido, run_terminado):
    salida = recorrido["carpeta"] / f"run_{recorrido['id_r']}_modelo"
    respuesta = client.post(f"/runs/{run_terminado['id_r']}/importar/modelo",
                            files={"archivo": ("m.zip", _zip(salida, "manifest.json", "topics.json",
                                                             "assignments.csv"))})
    assert respuesta.status_code == 409
    assert "cluster" in respuesta.json()["detail"]


# ── El cluster da lo mismo que la corrida local ──────────────────────────────

def test_el_preprocesamiento_del_cluster_da_lo_mismo_que_el_local(recorrido, run_terminado, session):
    from lib.db_manager.models import MessageVersion

    local = {
        str(id_m): texto or ""
        for id_m, texto in session.query(MessageVersion.id_m, MessageVersion.clean_message_mv)
        .filter(MessageVersion.id_pp == run_terminado["id_pp"])
    }
    cluster = {f["id_m"]: f["mensaje_procesado"] for f in recorrido["procesado"]}
    assert cluster == local


def test_el_modelo_del_cluster_agrupa_igual_que_el_local(recorrido, run_terminado, session):
    """Mismos textos, mismos hiperparámetros y la misma semilla: los mismos grupos.

    Se comparan los grupos de mensajes y no los ids de tópico, que cambian de un
    run a otro.
    """
    from lib.db_manager import crud

    def grupos(id_r):
        por_topico = {}
        for id_m, id_dt in crud.topic_assignments(session, id_r).items():
            por_topico.setdefault(id_dt, set()).add(id_m)
        return {frozenset(m) for m in por_topico.values()}

    def palabras(id_r):
        return {frozenset(w for w, _ in t.keywords_dt) for t in crud.topics_of_run(session, id_r)
                if t.keywords_dt}

    assert grupos(recorrido["id_r"]) == grupos(run_terminado["id_r"])
    assert palabras(recorrido["id_r"]) == palabras(run_terminado["id_r"])
