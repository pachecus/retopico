"""Endpoints de modelos, instancias de modelo y prompts del LLM.

Los prompts se leen y escriben en una copia del catálogo (fixture
`catalogo_de_prompts` en conftest.py): el real no se toca.
"""

import pytest

from conftest import PARAMS_LDA, nombre_unico

pytestmark = pytest.mark.db


# ── Modelos ──────────────────────────────────────────────────────────────────

def test_el_catalogo_trae_los_ocho_modelos(client):
    nombres = {m["name_mdl"] for m in client.get("/models").json()}
    assert nombres == {"BTM", "BDP", "BERTopic", "LDA", "GSDMM", "ETM", "LLM", "LLM_DOS_MODELOS"}


def test_cada_modelo_tiene_un_schema_de_parametros(client):
    for modelo in client.get("/models").json():
        schema = modelo["params_mdl"]
        assert schema["type"] == "object", modelo["name_mdl"]
        assert set(schema["required"]) <= set(schema["properties"]), modelo["name_mdl"]


def test_alta_edicion_y_baja_de_un_modelo(client):
    respuesta = client.post("/models", json={
        "name_mdl": nombre_unico("modelo"), "params_mdl": {"type": "object", "properties": {}},
    })
    assert respuesta.status_code == 201, respuesta.text
    id_mdl = respuesta.json()["id_mdl"]

    assert client.patch(f"/models/{id_mdl}", json={"desc_mdl": "editado"}).status_code == 200
    assert next(m for m in client.get("/models").json() if m["id_mdl"] == id_mdl)["desc_mdl"] == "editado"
    assert client.delete(f"/models/{id_mdl}").status_code == 200
    assert client.delete(f"/models/{id_mdl}").status_code == 404


def test_no_se_borra_un_modelo_con_instancias(client, id_modelo_lda, instancia_lda):
    assert client.delete(f"/models/{id_modelo_lda}").status_code == 400


def test_modelo_inexistente_da_404(client):
    assert client.patch("/models/999999", json={"desc_mdl": "x"}).status_code == 404


# ── Instancias ───────────────────────────────────────────────────────────────

def test_instancia_aparece_con_su_modelo(client, instancia_lda):
    instancia = next(i for i in client.get("/model-instances").json() if i["id_mi"] == instancia_lda)
    assert instancia["name_mdl"] == "LDA"
    assert instancia["params_mi"] == PARAMS_LDA


def test_instancia_con_parametros_fuera_del_schema_da_400(client, id_modelo_lda):
    for invalidos in ({**PARAMS_LDA, "num_topics": "muchos"}, {**PARAMS_LDA, "num_topics": 0}):
        respuesta = client.post("/model-instances", json={
            "id_mdl": id_modelo_lda, "name_mi": nombre_unico("mala"), "params_mi": invalidos})
        assert respuesta.status_code == 400, invalidos
        assert "validación" in respuesta.json()["detail"]


def test_instancia_de_modelo_inexistente_da_404(client):
    respuesta = client.post("/model-instances", json={"id_mdl": 999999, "name_mi": "x"})
    assert respuesta.status_code == 404


def test_editar_y_borrar_una_instancia(client, id_modelo_lda):
    id_mi = client.post("/model-instances", json={
        "id_mdl": id_modelo_lda, "name_mi": nombre_unico("lda"), "params_mi": PARAMS_LDA,
    }).json()["id_mi"]

    respuesta = client.patch(f"/model-instances/{id_mi}", json={"params_mi": {**PARAMS_LDA, "num_topics": 7}})
    assert respuesta.status_code == 200, respuesta.text
    malo = client.patch(f"/model-instances/{id_mi}", json={"params_mi": {**PARAMS_LDA, "num_topics": "x"}})
    assert malo.status_code == 400

    assert client.delete(f"/model-instances/{id_mi}").status_code == 200
    assert client.delete(f"/model-instances/{id_mi}").status_code == 404


def test_instancia_sin_modelo_entrenado_no_se_descarga(client, id_modelo_lda):
    id_mi = client.post("/model-instances", json={
        "id_mdl": id_modelo_lda, "name_mi": nombre_unico("lda"), "params_mi": PARAMS_LDA,
    }).json()["id_mi"]
    assert client.get(f"/model-instances/{id_mi}/modelo-entrenado").status_code == 404
    client.delete(f"/model-instances/{id_mi}")


@pytest.mark.lento
def test_instancia_entrenada_se_descarga(client, run_terminado):
    respuesta = client.get(f"/model-instances/{run_terminado['id_mi']}/modelo-entrenado")
    assert respuesta.status_code == 200
    assert respuesta.content


@pytest.mark.lento
def test_no_se_borra_una_instancia_en_uso(client, run_terminado):
    assert client.delete(f"/model-instances/{run_terminado['id_mi']}").status_code == 400


def test_instancia_llm_con_prompt_inexistente_da_400(client):
    id_llm = next(m["id_mdl"] for m in client.get("/models").json() if m["name_mdl"] == "LLM")
    respuesta = client.post("/model-instances", json={
        "id_mdl": id_llm, "name_mi": nombre_unico("llm"),
        "params_mi": {"proveedor": "huggingface", "model": "Qwen/Qwen2.5-1.5B-Instruct",
                      "prompt": "no-existe", "prompt_format": "auto", "num_topics": 5,
                      "sample_size": 10, "lote_descubrimiento": 5, "lote_asignacion": 5,
                      "max_chars_per_message": 100, "max_new_tokens": 100, "temperature": 0.0,
                      "seed": 1, "dispositivo": "cpu", "precision": "float32"},
    })
    assert respuesta.status_code == 400
    assert "no-existe" in respuesta.json()["detail"]


# ── Prompts ──────────────────────────────────────────────────────────────────

@pytest.fixture
def prompt_existente(client, catalogo_de_prompts):
    prompts = [p for p in client.get("/prompts").json() if not p.get("error")]
    if not prompts:
        pytest.skip("El catálogo de prompts está vacío (lib/prompts_llm/catalogo no se versiona)")
    return client.get(f"/prompts/{prompts[0]['id']}").json()


def test_variables_de_prompt_trae_las_estrategias(client):
    variables = client.get("/prompt-variables").json()
    assert variables["estrategias"] and variables["fases"]


def test_leer_y_bajar_un_prompt(client, prompt_existente):
    yaml = client.get(f"/prompts/{prompt_existente['id']}/yaml")
    assert yaml.status_code == 200
    assert prompt_existente["nombre"] in yaml.text


def test_prompt_inexistente_da_404(client):
    assert client.get("/prompts/no-existe").status_code == 404
    assert client.get("/prompts/no-existe/yaml").status_code == 404
    assert client.delete("/prompts/no-existe").status_code == 404


def test_crear_un_prompt_basado_en_otro_y_borrarlo(client, prompt_existente, catalogo_de_prompts):
    respuesta = client.post("/prompts", json={
        "nombre": nombre_unico("Prompt de prueba"), "estrategia": prompt_existente["estrategia"],
        "fases": prompt_existente["fases"], "basado_en": prompt_existente["id"],
    })
    assert respuesta.status_code == 201, respuesta.text
    id_prompt = respuesta.json()["id"]
    assert (catalogo_de_prompts / f"{id_prompt}.yaml").is_file()

    assert client.delete(f"/prompts/{id_prompt}").status_code == 200
    assert not (catalogo_de_prompts / f"{id_prompt}.yaml").exists()


def test_un_prompt_no_pisa_otro_con_el_mismo_nombre(client, prompt_existente):
    respuesta = client.post("/prompts", json={
        "nombre": prompt_existente["nombre"], "estrategia": prompt_existente["estrategia"],
        "fases": prompt_existente["fases"],
    })
    assert respuesta.status_code == 409


def test_prompt_con_fases_invalidas_da_422(client, prompt_existente):
    respuesta = client.post("/prompts", json={
        "nombre": nombre_unico("Prompt roto"), "estrategia": prompt_existente["estrategia"], "fases": {},
    })
    assert respuesta.status_code == 422
    assert isinstance(respuesta.json()["detail"], list)


def test_importar_el_yaml_de_un_prompt_que_ya_esta_da_409(client, prompt_existente):
    yaml = client.get(f"/prompts/{prompt_existente['id']}/yaml").content
    respuesta = client.post("/prompts/importar", files={"archivo": ("p.yaml", yaml)})
    assert respuesta.status_code == 409


def test_importar_algo_que_no_es_texto_da_400(client):
    respuesta = client.post("/prompts/importar", files={"archivo": ("p.yaml", b"\xff\xfe\x00")})
    assert respuesta.status_code == 400
