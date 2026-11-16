"""Lo que vuelve del cluster y lo que se le manda: los casos que `e2e/test_cluster.py`
no recorre. Es lo más delicado de la API, porque escribe en la base y en disco: cada
import mal aceptado corrompe datos sin aviso.

Los resultados se arman a mano, sin entrenar: acá importa qué se acepta y qué no.
"""

import csv
import io
import json
import zipfile
from datetime import datetime

import pytest

from conftest import PARAMS_LDA, de_la_api, nombre_unico, params_de_dia, parchear_en_la_api

pytestmark = pytest.mark.db

MANIFIESTO, TOPICOS, ASIGNACIONES = "manifest.json", "topics.json", "assignments.csv"


def _zip(archivos: dict) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as zf:
        for nombre, contenido in archivos.items():
            zf.writestr(nombre, contenido)
    return buffer.getvalue()


def _resultado(id_r, ids, prefijo="", manifiesto=None, sin=(), extra=None):
    """El .zip que arma `cluster/modeling.sbatch`, con un solo tópico para todos."""
    from lib.resultado_modelo import COLUMNAS_ASIGNACIONES, FORMATO

    base = {"formato": FORMATO, "completo": True, "documentos": len(ids), "topicos": 1, "outliers": 0,
            "inicio": "2026-01-01T10:00:00", "modelo": {"nombre": "LDA", "entrenar": True}, "run": {"id_r": id_r}}
    filas = [",".join(COLUMNAS_ASIGNACIONES), *(f"{i},0,0.9" for i in ids)]
    archivos = {
        MANIFIESTO: json.dumps({**base, **(manifiesto or {})}),
        TOPICOS: json.dumps([{"topic_idx": 0, "name": "Un tema", "keywords": [["hola", 0.5]], "is_outlier": False}]),
        ASIGNACIONES: "\n".join(filas) + "\n",
        **(extra or {}),
    }
    return _zip({prefijo + n: c for n, c in archivos.items() if n not in sin})


def _subir(client, id_r, ruta, contenido, nombre="archivo.bin"):
    return client.post(f"/runs/{id_r}/{ruta}", files={"archivo": (nombre, contenido)})


def _csv_procesado(client, id_r):
    """El CSV que devuelve el preprocesamiento del cluster, con un texto por mensaje."""
    ids = [int(f["id_m"]) for f in csv.DictReader(io.StringIO(client.get(f"/runs/{id_r}/exportar/csv").text))]
    return ids, ("id_m,mensaje_procesado\n" + "".join(f"{i},texto {i}\n" for i in ids)).encode()


def _pipeline(client):
    modulos = {m["name_p"]: m["id_p"] for m in client.get("/preprocessing/modules").json()}
    id_pp = client.post("/preprocessing/pipelines", json={"name_pp": nombre_unico("importaciones")}).json()["id_pp"]
    client.put(f"/preprocessing/pipelines/{id_pp}/sequence", json={"secuencia": [modulos["Identidad"]]})
    return id_pp


def _run(client, id_pp, params_r, id_mi=None, entrena=True, id_ss=None):
    respuesta = client.post("/runs", json={"id_pp": id_pp, "id_mi": id_mi, "id_ss": id_ss, "is_training_r": entrena,
                                           "for_cluster": True, "desc_r": "Tarea de importaciones", "params_r": params_r})
    assert respuesta.status_code == 201, respuesta.text
    return respuesta.json()["id_r"]


@pytest.fixture(scope="module")
def procesado(client, snapshot_2019, dia_chico):
    """Un pipeline con los mensajes del día ya procesados, importando el CSV de una
    tarea de sólo preprocesamiento, que ese import cierra."""
    id_pp = _pipeline(client)
    id_r = _run(client, id_pp, params_de_dia(dia_chico), id_ss=snapshot_2019.id_ss)
    ids, contenido = _csv_procesado(client, id_r)
    respuesta = _subir(client, id_r, "importar", contenido, "procesado.csv")
    return {"id_pp": id_pp, "ids": ids, "id_ss": snapshot_2019.id_ss, "params": params_de_dia(dia_chico),
            "cierre": respuesta}


@pytest.fixture
def corrida(client, procesado, id_modelo_lda, session):
    """Una tarea del cluster esperando el resultado, con el preprocesamiento completo."""
    from lib.db_manager.models import Evaluation

    id_mi = client.post("/model-instances", json={"id_mdl": id_modelo_lda, "name_mi": nombre_unico("lda_import"),
                                                  "params_mi": PARAMS_LDA}).json()["id_mi"]
    id_r = _run(client, procesado["id_pp"], procesado["params"], id_mi=id_mi, id_ss=procesado["id_ss"])
    yield {"id_r": id_r, "id_mi": id_mi, "ids": procesado["ids"]}
    # Cerrar en FINISHED encola las evaluaciones: que no queden para otros tests.
    session.query(Evaluation).filter(Evaluation.id_r == id_r).delete(synchronize_session=False)
    session.commit()


# ── El CSV procesado ─────────────────────────────────────────────────────────

def test_el_csv_cierra_una_tarea_sin_modelo(procesado):
    assert procesado["cierre"].status_code == 200, procesado["cierre"].text
    cuerpo = procesado["cierre"].json()
    assert cuerpo["status_r"] == "FINISHED" and cuerpo["importados"] == len(procesado["ids"])
    assert "quedó FINISHED" in cuerpo["mensaje"]


def test_el_csv_no_cierra_una_tarea_con_modelo(client, corrida):
    id_r = corrida["id_r"]
    cuerpo = _subir(client, id_r, "importar", "id_m,mensaje_procesado\n".encode()).json()
    assert cuerpo["status_r"] == "INTERRUPTED" and "importá el .zip" in cuerpo["mensaje"]


def test_el_csv_completa_una_tarea_con_modelo_ya_terminada(client, run_terminado):
    # Para el caso de una que se cerró sin sus textos: no cambia el estado.
    textos = client.get(f"/runs/{run_terminado['id_r']}/exportar/textos").content
    cuerpo = _subir(client, run_terminado["id_r"], "importar", textos, "textos.csv").json()
    assert cuerpo["status_r"] == "FINISHED" and cuerpo["importados"] > 0
    assert "quedó" not in cuerpo["mensaje"] and "importá" not in cuerpo["mensaje"]


def test_el_csv_de_un_run_inexistente_da_404(client):
    assert _subir(client, 999999, "importar", b"id_m,mensaje_procesado\n").status_code == 404


def test_un_csv_que_no_es_utf8_se_rechaza(client, corrida):
    respuesta = _subir(client, corrida["id_r"], "importar", "id_m,mensaje_procesado\n1,canción\n".encode("latin-1"))
    assert respuesta.status_code == 400 and "UTF-8" in respuesta.json()["detail"]


def test_un_id_de_mensaje_invalido_dice_en_que_fila_esta(client, corrida):
    respuesta = _subir(client, corrida["id_r"], "importar", b"id_m,mensaje_procesado\n,sin id\nabc,hola\n")
    assert respuesta.status_code == 400
    assert respuesta.json()["detail"] == "id_m inválido en la fila 3: 'abc'"


def test_si_guardar_el_csv_falla_no_queda_nada_a_medias(client, corrida, monkeypatch):
    def falla(*args):
        raise RuntimeError("se cortó la base")
    monkeypatch.setattr("lib.db_manager.crud.guardar_versiones_mensajes", falla)
    contenido = f"id_m,mensaje_procesado\n{corrida['ids'][0]},hola\n".encode()
    respuesta = _subir(client, corrida["id_r"], "importar", contenido)
    assert respuesta.status_code == 400 and "Error al importar: se cortó la base" == respuesta.json()["detail"]


def test_un_http_exception_al_guardar_el_csv_pasa_tal_cual(client, corrida, monkeypatch):
    from fastapi import HTTPException

    def falla(*args):
        raise HTTPException(status_code=418, detail="tal cual")
    monkeypatch.setattr("lib.db_manager.crud.guardar_versiones_mensajes", falla)
    contenido = f"id_m,mensaje_procesado\n{corrida['ids'][0]},hola\n".encode()
    assert _subir(client, corrida["id_r"], "importar", contenido).status_code == 418


# ── El resultado del modelo ──────────────────────────────────────────────────

def test_el_resultado_se_acepta_en_una_carpeta_del_zip_y_sin_hora_de_inicio(client, corrida):
    id_r = corrida["id_r"]
    contenido = _resultado(id_r, corrida["ids"], prefijo="carpeta/", manifiesto={"inicio": "no es una fecha"})
    respuesta = _subir(client, id_r, "importar/modelo", contenido)
    assert respuesta.status_code == 200, respuesta.text
    assert respuesta.json()["status_r"] == "FINISHED"
    assert client.get(f"/runs/{id_r}").json()["status_r"] == "FINISHED"


def test_el_resultado_de_un_run_inexistente_da_404(client):
    assert _subir(client, 999999, "importar/modelo", b"x").status_code == 404


def test_un_resultado_que_no_es_zip_se_rechaza(client, corrida):
    respuesta = _subir(client, corrida["id_r"], "importar/modelo", b"esto no es un zip")
    assert respuesta.status_code == 400 and "no es un .zip" in respuesta.json()["detail"]


def test_un_zip_con_dos_manifiestos_se_rechaza(client, corrida):
    contenido = _resultado(corrida["id_r"], corrida["ids"], extra={f"otra/{MANIFIESTO}": "{}"})
    respuesta = _subir(client, corrida["id_r"], "importar/modelo", contenido)
    assert respuesta.status_code == 400 and "trae 2" in respuesta.json()["detail"]


@pytest.mark.parametrize("falta", [TOPICOS, ASIGNACIONES])
def test_un_zip_incompleto_dice_que_le_falta(client, corrida, falta):
    contenido = _resultado(corrida["id_r"], corrida["ids"], sin=(falta,))
    respuesta = _subir(client, corrida["id_r"], "importar/modelo", contenido)
    assert respuesta.status_code == 400 and falta in respuesta.json()["detail"]


def test_un_resultado_de_otro_formato_se_rechaza(client, corrida):
    contenido = _resultado(corrida["id_r"], corrida["ids"], manifiesto={"formato": 999})
    respuesta = _subir(client, corrida["id_r"], "importar/modelo", contenido)
    assert respuesta.status_code == 400 and "Formato 999" in respuesta.json()["detail"]


def test_un_resultado_ajeno_dice_todo_lo_que_no_corresponde(client, corrida):
    contenido = _resultado(corrida["id_r"], corrida["ids"], manifiesto={
        "modelo": {"nombre": "BTM", "entrenar": False}, "run": {"id_r": 999999}})
    respuesta = _subir(client, corrida["id_r"], "importar/modelo", contenido)
    assert respuesta.status_code == 409
    detalle = respuesta.json()["detail"]
    assert "es de 'BTM'" in detalle
    assert "es de inferencia y la corrida es de entrenamiento" in detalle
    assert "se exportó para la corrida 999999" in detalle
    assert client.get(f"/runs/{corrida['id_r']}").json()["status_r"] == "INTERRUPTED"


def test_mensajes_que_no_estan_en_la_base_no_guardan_nada(client, corrida):
    respuesta = _subir(client, corrida["id_r"], "importar/modelo", _resultado(corrida["id_r"], [999999999]))
    assert respuesta.status_code == 400 and "no existen en esta base" in respuesta.json()["detail"]
    assert client.get(f"/runs/{corrida['id_r']}").json()["status_r"] == "INTERRUPTED"


def test_si_guardar_el_resultado_falla_la_tarea_sigue_esperando(client, corrida, monkeypatch):
    def falla(*args, **kwargs):
        raise RuntimeError("se cortó la base")
    monkeypatch.setattr("lib.db_manager.crud.guardar_resultado_modelo", falla)
    respuesta = _subir(client, corrida["id_r"], "importar/modelo", _resultado(corrida["id_r"], corrida["ids"]))
    assert respuesta.status_code == 400
    assert respuesta.json()["detail"] == "Error al importar: RuntimeError: se cortó la base"
    assert client.get(f"/runs/{corrida['id_r']}").json()["status_r"] == "INTERRUPTED"


def test_una_corrida_que_ya_tiene_topicos_no_recibe_otro_resultado(client, corrida, session):
    from lib.db_manager.models import Run

    id_r = corrida["id_r"]
    assert _subir(client, id_r, "importar/modelo", _resultado(id_r, corrida["ids"])).status_code == 200
    # El reintento la devuelve a INTERRUPTED sin borrarle los tópicos.
    session.query(Run).filter(Run.id_r == id_r).update({Run.status_r: "INTERRUPTED"})
    session.commit()
    respuesta = _subir(client, id_r, "importar/modelo", _resultado(id_r, corrida["ids"]))
    assert respuesta.status_code == 409 and "ya tiene tópicos" in respuesta.json()["detail"]


# ── El modelo entrenado ──────────────────────────────────────────────────────

@pytest.fixture
def modelos_dir(tmp_path, monkeypatch):
    """Donde el orquestador local busca los modelos: acá, una carpeta temporal."""
    carpeta = tmp_path / "modelos"
    parchear_en_la_api(monkeypatch, "MODELOS_DIR", carpeta)
    return carpeta


def _manifiesto_entrenado(id_r, nombre="LDA"):
    return json.dumps({"modelo": {"nombre": nombre}, "run": {"id_r": id_r}})


def test_modelo_entrenado_de_un_run_inexistente_da_404(client):
    assert _subir(client, 999999, "importar/modelo-entrenado", b"x").status_code == 404


@pytest.mark.parametrize("contenido, motivo", [
    (b"esto no es un zip", "no es un .zip"),
    (_zip({"modelo.pkl": b"x"}), f"Al zip le falta {MANIFIESTO}"),
])
def test_modelo_entrenado_invalido_se_rechaza(client, corrida, modelos_dir, contenido, motivo):
    respuesta = _subir(client, corrida["id_r"], "importar/modelo-entrenado", contenido)
    assert respuesta.status_code == 400 and motivo in respuesta.json()["detail"]
    assert not modelos_dir.exists()


def test_un_zip_sin_el_modelo_se_rechaza(client, corrida, modelos_dir):
    contenido = _zip({MANIFIESTO: _manifiesto_entrenado(corrida["id_r"]), "otra_cosa.txt": b"x"})
    respuesta = _subir(client, corrida["id_r"], "importar/modelo-entrenado", contenido)
    assert respuesta.status_code == 400 and "no trae modelo.pkl" in respuesta.json()["detail"]


def test_un_zip_con_rutas_hacia_afuera_no_escribe_nada(client, corrida, modelos_dir, tmp_path):
    """Lo que se llama zip slip: `modelo/../../x` escribiría fuera de la carpeta."""
    contenido = _zip({MANIFIESTO: _manifiesto_entrenado(corrida["id_r"]), "modelo/../../afuera.txt": b"malicioso"})
    respuesta = _subir(client, corrida["id_r"], "importar/modelo-entrenado", contenido)
    assert respuesta.status_code == 400 and "Ruta inválida" in respuesta.json()["detail"]
    assert not list(tmp_path.rglob("afuera.txt"))
    assert not modelos_dir.exists()


def test_una_carpeta_de_modelo_se_guarda_se_reemplaza_y_se_baja_comprimida(client, corrida, modelos_dir):
    id_r, id_mi = corrida["id_r"], corrida["id_mi"]
    manifiesto = _manifiesto_entrenado(id_r)
    primero = _zip({MANIFIESTO: manifiesto, "modelo/pesos.bin": b"viejo", "modelo/sub/config.json": b"{}"})
    assert _subir(client, id_r, "importar/modelo-entrenado", primero).status_code == 200

    destino = modelos_dir / f"modelo_{id_mi}"
    assert (destino / "pesos.bin").read_bytes() == b"viejo" and (destino / "sub" / "config.json").is_file()

    # Un import anterior cortado dejó su temporal: no molesta.
    (modelos_dir / f"modelo_{id_mi}.nuevo").mkdir()
    (modelos_dir / f"modelo_{id_mi}.nuevo" / "resto").write_bytes(b"resto")
    segundo = _zip({MANIFIESTO: manifiesto, "modelo/pesos.bin": b"nuevo"})
    assert _subir(client, id_r, "importar/modelo-entrenado", segundo).status_code == 200
    assert (destino / "pesos.bin").read_bytes() == b"nuevo"
    assert not (destino / "sub").exists()               # se reemplaza entero, no se mezcla
    assert not (modelos_dir / f"modelo_{id_mi}.nuevo").exists()

    bajado = client.get(f"/model-instances/{id_mi}/modelo-entrenado")
    assert bajado.status_code == 200 and bajado.headers["content-type"] == "application/zip"
    with zipfile.ZipFile(io.BytesIO(bajado.content)) as zf:
        assert zf.read(f"modelo_{id_mi}/pesos.bin") == b"nuevo"


def test_un_pkl_se_reemplaza_aunque_haya_quedado_un_temporal(client, corrida, modelos_dir):
    id_r, id_mi = corrida["id_r"], corrida["id_mi"]
    contenido = _zip({MANIFIESTO: _manifiesto_entrenado(id_r), "modelo.pkl": b"uno"})
    assert _subir(client, id_r, "importar/modelo-entrenado", contenido).status_code == 200
    (modelos_dir / f"modelo_{id_mi}.pkl.nuevo").write_bytes(b"cortado")
    contenido = _zip({MANIFIESTO: _manifiesto_entrenado(id_r), "modelo.pkl": b"dos"})
    assert _subir(client, id_r, "importar/modelo-entrenado", contenido).status_code == 200
    assert (modelos_dir / f"modelo_{id_mi}.pkl").read_bytes() == b"dos"
    assert not (modelos_dir / f"modelo_{id_mi}.pkl.nuevo").exists()


def test_bajar_el_modelo_de_una_instancia_inexistente_da_404(client):
    assert client.get("/model-instances/999999/modelo-entrenado").status_code == 404


# ── Lo que se exporta ────────────────────────────────────────────────────────

def test_los_textos_de_una_tarea_sin_mensajes_no_se_exportan(client, procesado):
    id_r = _run(client, procesado["id_pp"], {"fecha_inicio": "1990-01-01", "fecha_fin": "1990-01-02"})
    respuesta = client.get(f"/runs/{id_r}/exportar/textos")
    assert respuesta.status_code == 409 and "no tiene mensajes" in respuesta.json()["detail"]


def test_los_textos_con_preprocesamiento_incompleto_no_se_exportan(client, procesado):
    id_r = _run(client, _pipeline(client), procesado["params"], id_ss=procesado["id_ss"])
    respuesta = client.get(f"/runs/{id_r}/exportar/textos")
    assert respuesta.status_code == 409 and "Faltan preprocesar" in respuesta.json()["detail"]


def test_los_textos_salen_completos_aunque_sean_mas_que_un_tramo_del_stream(client, snapshot_2019, dia_chico):
    # El generador entrega de a 500 filas: un día entero son unos 3.000 mensajes.
    fecha = {"fecha_inicio": dia_chico["fecha"], "fecha_fin": dia_chico["fecha"]}
    id_r = _run(client, _pipeline(client), fecha, id_ss=snapshot_2019.id_ss)
    ids, contenido = _csv_procesado(client, id_r)
    assert len(ids) > 500
    assert _subir(client, id_r, "importar", contenido, "procesado.csv").status_code == 200
    filas = list(csv.DictReader(io.StringIO(client.get(f"/runs/{id_r}/exportar/textos").text)))
    assert sorted(int(f["id_m"]) for f in filas) == sorted(ids)


def _params_llm(id_prompt):
    return {"proveedor": "huggingface", "model": "Qwen/Qwen2.5-1.5B-Instruct", "prompt": id_prompt,
            "prompt_format": "auto", "num_topics": 5, "sample_size": 10, "lote_descubrimiento": 5,
            "lote_asignacion": 5, "max_chars_per_message": 100, "max_new_tokens": 100, "temperature": 0.0,
            "seed": 1, "dispositivo": "cpu", "precision": "float32"}


def test_el_yaml_lleva_el_prompt_completo_y_falla_si_ya_no_esta(client, procesado, catalogo_de_prompts):
    import yaml

    prompts = [p for p in client.get("/prompts").json() if not p.get("error")]
    if not prompts:
        pytest.skip("El catálogo de prompts está vacío (lib/prompts_llm/catalogo no se versiona)")
    id_prompt = prompts[0]["id"]
    id_llm = next(m["id_mdl"] for m in client.get("/models").json() if m["name_mdl"] == "LLM")
    respuesta = client.post("/model-instances", json={"id_mdl": id_llm, "name_mi": nombre_unico("llm"),
                                                      "params_mi": _params_llm(id_prompt)})
    assert respuesta.status_code == 201, respuesta.text
    id_r = _run(client, procesado["id_pp"], procesado["params"], id_mi=respuesta.json()["id_mi"], id_ss=procesado["id_ss"])

    config = yaml.safe_load(client.get(f"/runs/{id_r}/exportar/yaml").text)
    # El cluster no tiene el catálogo: viaja el prompt entero y no su id.
    assert isinstance(config["modelo"]["params"]["prompt"], dict)

    (catalogo_de_prompts / f"{id_prompt}.yaml").unlink()
    faltante = client.get(f"/runs/{id_r}/exportar/yaml")
    assert faltante.status_code == 409 and "prompt que no se puede exportar" in faltante.json()["detail"]


def test_el_yaml_de_una_inferencia_sin_entrenamiento_no_se_exporta(client, procesado, id_modelo_lda):
    id_mi = client.post("/model-instances", json={"id_mdl": id_modelo_lda, "name_mi": nombre_unico("sin_entrenar"),
                                                  "params_mi": PARAMS_LDA}).json()["id_mi"]
    id_r = _run(client, procesado["id_pp"], procesado["params"], id_mi=id_mi, entrena=False, id_ss=procesado["id_ss"])
    respuesta = client.get(f"/runs/{id_r}/exportar/yaml")
    assert respuesta.status_code == 409 and "no tiene ninguna corrida de entrenamiento" in respuesta.json()["detail"]


def test_el_yaml_de_una_inferencia_dice_donde_esta_el_modelo(client, procesado, run_terminado):
    import yaml

    id_r = _run(client, procesado["id_pp"], procesado["params"], id_mi=run_terminado["id_mi"], entrena=False,
                id_ss=procesado["id_ss"])
    modelo = yaml.safe_load(client.get(f"/runs/{id_r}/exportar/yaml").text)["modelo"]
    assert modelo["run_entrenamiento"] == run_terminado["id_r"]
    assert modelo["entrenamiento_en_cluster"] is False


def test_el_yaml_de_un_pipeline_con_un_paso_sin_modulo_no_se_exporta(client, procesado):
    # Mejor fallar acá que mandar al cluster algo que recién falla al arrancar.
    id_p = client.post("/preprocessing/modules", json={"name_p": nombre_unico("sin_modulo"), "version_p": "1.0",
                                                       "params_p": {"algo": 1}}).json()["id_p"]
    id_pp = client.post("/preprocessing/pipelines", json={"name_pp": nombre_unico("sin_modulo")}).json()["id_pp"]
    client.put(f"/preprocessing/pipelines/{id_pp}/sequence", json={"secuencia": [id_p]})
    id_r = _run(client, id_pp, procesado["params"], id_ss=procesado["id_ss"])
    try:
        respuesta = client.get(f"/runs/{id_r}/exportar/yaml")
        assert respuesta.status_code == 409 and "no tiene 'modulo'" in respuesta.json()["detail"]
    finally:
        # Un módulo sin `modulo` no puede quedar: otros tests revisan todo el catálogo.
        client.delete(f"/runs/{id_r}")
        client.delete(f"/preprocessing/pipelines/{id_pp}")
        client.delete(f"/preprocessing/modules/{id_p}")


def test_el_yaml_de_un_pipeline_que_ya_no_existe_da_404(client, procesado, monkeypatch):
    id_r = _run(client, _pipeline(client), procesado["params"], id_ss=procesado["id_ss"])
    monkeypatch.setattr("lib.db_manager.crud.obtener_pipeline_con_pasos", lambda *args: None)
    assert client.get(f"/runs/{id_r}/exportar/yaml").status_code == 404


def test_la_fecha_de_inicio_del_manifiesto_es_opcional():
    _inicio_del_manifiesto = de_la_api("_inicio_del_manifiesto")

    assert _inicio_del_manifiesto({"inicio": "2026-01-01T10:00:00"}) == datetime(2026, 1, 1, 10)
    assert _inicio_del_manifiesto({}) is None
    assert _inicio_del_manifiesto({"inicio": None}) is None
