"""Endpoints de /preprocessing: catálogo de módulos, pipelines y sandbox."""

import pytest

from conftest import nombre_unico

pytestmark = pytest.mark.db


@pytest.fixture
def modulo(client):
    respuesta = client.post("/preprocessing/modules", json={
        "name_p": nombre_unico("modulo"), "version_p": "1.0.0",
        "desc_p": "Creado por los tests", "params_p": {"modulo": "identity"},
    })
    assert respuesta.status_code == 201, respuesta.text
    id_p = respuesta.json()["id_p"]
    yield id_p
    client.delete(f"/preprocessing/modules/{id_p}")


@pytest.fixture
def pipeline(client):
    respuesta = client.post("/preprocessing/pipelines", json={"name_pp": nombre_unico("pipeline")})
    assert respuesta.status_code == 201, respuesta.text
    id_pp = respuesta.json()["id_pp"]
    yield id_pp
    client.delete(f"/preprocessing/pipelines/{id_pp}")


# ── Módulos ──────────────────────────────────────────────────────────────────

def test_el_catalogo_trae_los_pasos_de_los_readme(client):
    nombres = {m["name_p"] for m in client.get("/preprocessing/modules").json()}
    assert {"Identidad", "Limpieza de ruido superficial", "Lematización (simplemma)"} <= nombres


def test_detalle_de_modulo_incluye_params(client, modulo):
    detalle = client.get(f"/preprocessing/modules/{modulo}").json()
    assert detalle["params_p"] == {"modulo": "identity"}


def test_la_fecha_de_un_modulo_es_fija(client):
    id_p = client.post("/preprocessing/modules", json={
        "name_p": nombre_unico("modulo"), "version_p": "1.0.0", "date_p": "2026-01-15",
        "params_p": {"modulo": "identity"},
    }).json()["id_p"]
    try:
        # date_p no está en el payload de edición: se ignora.
        client.patch(f"/preprocessing/modules/{id_p}", json={"desc_p": "x", "date_p": "2020-01-01"})
        assert client.get(f"/preprocessing/modules/{id_p}").json()["date_p"].startswith("2026-01-15")
    finally:
        client.delete(f"/preprocessing/modules/{id_p}")


def test_modulo_inexistente_da_404(client):
    assert client.get("/preprocessing/modules/999999").status_code == 404
    assert client.patch("/preprocessing/modules/999999", json={"desc_p": "x"}).status_code == 404
    assert client.delete("/preprocessing/modules/999999").status_code == 404


def test_editar_un_modulo(client, modulo):
    respuesta = client.patch(f"/preprocessing/modules/{modulo}", json={"version_p": "1.1.0"})
    assert respuesta.status_code == 200, respuesta.text
    assert client.get(f"/preprocessing/modules/{modulo}").json()["version_p"] == "1.1.0"


def test_editar_sin_campos_da_400(client, modulo):
    assert client.patch(f"/preprocessing/modules/{modulo}", json={}).status_code == 400


def test_no_se_borra_un_modulo_que_usa_un_pipeline(client, modulo, pipeline):
    client.put(f"/preprocessing/pipelines/{pipeline}/sequence", json={"secuencia": [modulo]})
    assert client.delete(f"/preprocessing/modules/{modulo}").status_code == 409
    client.put(f"/preprocessing/pipelines/{pipeline}/sequence", json={"secuencia": []})


# ── Pipelines ────────────────────────────────────────────────────────────────

def test_secuencia_queda_en_el_orden_pedido(client, pipeline):
    modulos = [m["id_p"] for m in client.get("/preprocessing/modules").json()][:3]
    orden = list(reversed(modulos))
    assert client.put(f"/preprocessing/pipelines/{pipeline}/sequence",
                      json={"secuencia": orden}).status_code == 200

    detalle = client.get(f"/preprocessing/pipelines/{pipeline}").json()
    assert [p["id_p"] for p in detalle["pasos"]] == orden
    assert [p["order_ps"] for p in detalle["pasos"]] == sorted(p["order_ps"] for p in detalle["pasos"])

    listado = next(p for p in client.get("/preprocessing/pipelines").json() if p["id_pp"] == pipeline)
    assert listado["steps_count"] == 3


def test_secuencia_con_un_modulo_repetido_o_inexistente_da_400(client, pipeline):
    id_p = client.get("/preprocessing/modules").json()[0]["id_p"]
    for secuencia in ([id_p, id_p], [999999]):
        respuesta = client.put(f"/preprocessing/pipelines/{pipeline}/sequence", json={"secuencia": secuencia})
        assert respuesta.status_code == 400, secuencia


def test_secuencia_de_pipeline_inexistente_da_404(client):
    assert client.put("/preprocessing/pipelines/999999/sequence", json={"secuencia": []}).status_code == 404


def test_renombrar_un_pipeline(client, pipeline):
    nuevo = nombre_unico("renombrado")
    assert client.patch(f"/preprocessing/pipelines/{pipeline}", json={"name_pp": nuevo}).status_code == 200
    assert client.get(f"/preprocessing/pipelines/{pipeline}").json()["name_pp"] == nuevo


def test_pipeline_inexistente_da_404(client):
    assert client.get("/preprocessing/pipelines/999999").status_code == 404
    assert client.patch("/preprocessing/pipelines/999999", json={"name_pp": "x"}).status_code == 404
    assert client.delete("/preprocessing/pipelines/999999").status_code == 404


@pytest.mark.lento
def test_no_se_borra_un_pipeline_con_mensajes_procesados(client, run_terminado):
    assert client.delete(f"/preprocessing/pipelines/{run_terminado['id_pp']}").status_code == 409


# ── Cobertura y sandbox ──────────────────────────────────────────────────────

@pytest.mark.lento
def test_cobertura_muestra_lo_procesado_por_el_pipeline(client, run_terminado):
    cobertura = client.get("/preprocessing/coverage").json()
    fila = next(f for f in cobertura if f["id_pp"] == run_terminado["id_pp"])
    assert run_terminado["cantidad"] in fila.values()


@pytest.mark.lento
def test_sandbox_conteo_de_lo_procesado(client, run_terminado):
    conteo = client.get("/preprocessing/sandbox/conteo", params={"id_pp": run_terminado["id_pp"]})
    assert conteo.json()["cantidad"] == run_terminado["cantidad"]


@pytest.mark.lento
@pytest.mark.xfail(strict=True, reason=(
    "Bug: crud._query_mensajes_procesados compara date_m <= fecha_fin con la fecha "
    "pelada (medianoche) y deja afuera el último día del rango. Cuando se corrija, "
    "este test pasa y hay que sacarle el xfail."))
def test_sandbox_incluye_el_ultimo_dia_del_rango(client, run_terminado):
    dia = {"fecha_inicio": run_terminado["fecha"], "fecha_fin": run_terminado["fecha"]}
    conteo = client.get("/preprocessing/sandbox/conteo", params={"id_pp": run_terminado["id_pp"], **dia})
    assert conteo.json()["cantidad"] == run_terminado["cantidad"]


@pytest.mark.lento
def test_sandbox_muestreo_trae_original_y_limpio(client, run_terminado):
    filas = client.get("/preprocessing/sandbox/muestreo",
                       params={"id_pp": run_terminado["id_pp"], "cantidad": 5}).json()
    assert len(filas) == 5
    assert {"mensaje_original", "mensaje_limpio"} <= set(filas[0])


@pytest.mark.parametrize("cantidad", [0, 101])
def test_sandbox_acota_la_cantidad(client, cantidad):
    assert client.get("/preprocessing/sandbox/muestreo",
                      params={"id_pp": 1, "cantidad": cantidad}).status_code == 400


def test_sandbox_rechaza_fechas_invertidas(client):
    params = {"id_pp": 1, "fecha_inicio": "2019-05-02", "fecha_fin": "2019-05-01"}
    assert client.get("/preprocessing/sandbox/conteo", params=params).status_code == 400
