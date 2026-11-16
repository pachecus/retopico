"""Endpoints del scheduler y de la configuración de recolección.

`schedule` no viaja con el corpus (ver corpus_io.md), así que los jobs que se
prueban los crea cada test.
"""

import pytest

from conftest import nombre_unico

pytestmark = pytest.mark.db


@pytest.fixture
def id_reddit(client):
    return next(r["id_sm"] for r in client.get("/social-media").json() if r["name_sm"] == "Reddit")


@pytest.fixture
def job(client, id_reddit):
    respuesta = client.post("/scheduler/jobs", json={
        "id_sm": id_reddit, "service_s": nombre_unico("reddit"),
        "window_start_time_s": "03:00:00", "enabled_s": False,
    })
    assert respuesta.status_code == 201, respuesta.text
    id_schedule = respuesta.json()["id_schedule"]
    yield id_schedule
    client.delete(f"/scheduler/jobs/{id_schedule}")


# ── Jobs ─────────────────────────────────────────────────────────────────────

def test_job_creado_aparece_en_la_lista_y_en_el_detalle(client, job):
    assert job in {j["id_schedule"] for j in client.get("/scheduler/jobs").json()}
    detalle = client.get(f"/scheduler/jobs/{job}").json()
    assert detalle["status_s"] == "READY"
    assert str(detalle["window_start_time_s"]).startswith("03:00")


@pytest.mark.parametrize("hora", ["23:30:00", "22:30:00"])
def test_ventana_que_cruza_medianoche_se_rechaza(client, id_reddit, hora):
    respuesta = client.post("/scheduler/jobs", json={
        "id_sm": id_reddit, "service_s": "x", "window_start_time_s": hora})
    assert respuesta.status_code == 422


def test_editar_un_job(client, job):
    respuesta = client.patch(f"/scheduler/jobs/{job}", json={"window_start_time_s": "04:15:00"})
    assert respuesta.status_code == 200, respuesta.text
    assert str(client.get(f"/scheduler/jobs/{job}").json()["window_start_time_s"]).startswith("04:15")


def test_el_cliente_no_puede_poner_un_job_en_running(client, job):
    assert client.patch(f"/scheduler/jobs/{job}", json={"status_s": "RUNNING"}).status_code == 422


def test_editar_sin_campos_da_400(client, job):
    assert client.patch(f"/scheduler/jobs/{job}", json={}).status_code == 400


def test_job_inexistente_da_404(client):
    assert client.get("/scheduler/jobs/999999").status_code == 404
    assert client.patch("/scheduler/jobs/999999", json={"enabled_s": True}).status_code == 404
    assert client.delete("/scheduler/jobs/999999").status_code == 404


def test_dos_jobs_habilitados_juntos_avisan_solapamiento(client, id_reddit):
    ids = []
    try:
        for _ in range(2):
            respuesta = client.post("/scheduler/jobs", json={
                "id_sm": id_reddit, "service_s": nombre_unico("solapado"),
                "window_start_time_s": "05:00:00", "enabled_s": True})
            ids.append(respuesta.json()["id_schedule"])
        assert respuesta.json()["advertencias"], "el segundo job no avisó el solapamiento"
        assert any(set(ids) <= set(s["ids"]) for s in client.get("/scheduler/solapamientos").json())
    finally:
        for id_schedule in ids:
            client.delete(f"/scheduler/jobs/{id_schedule}")


def test_reactivar_responde_cuantos(client):
    respuesta = client.post("/scheduler/reactivar")
    assert respuesta.status_code == 200
    assert respuesta.json()["reactivados"] >= 0


def test_salud_sin_paradas_da_404(client):
    # Los logs de los tests van a /tmp/logs, donde nunca hubo una parada.
    assert client.get("/scheduler/salud").status_code == 404


def test_logs_de_un_job_sin_corridas(client, job):
    assert client.get(f"/scheduler/jobs/{job}/logs").json() == []
    assert client.get(f"/scheduler/jobs/{job}/logs/otro_job").status_code == 404
    assert isinstance(client.get("/scheduler/logs/huerfanos").json(), list)


# ── Recolección ─────────────────────────────────────────────────────────────────

def test_config_de_recoleccion(client):
    config = client.get("/collection/config").json()
    assert {"anio", "anio_inicio", "ventana_utc", "cobertura"} <= set(config)


def test_mover_la_ventana_al_mismo_anio_no_cambia_nada(client):
    anio = client.get("/collection/config").json()["anio"]
    respuesta = client.put("/collection/config/anio", json={"anio": anio})
    assert respuesta.status_code == 200
    assert respuesta.json()["mensaje"] == "La ventana ya estaba en ese año"


def test_saltar_anios_sin_forzar_da_409(client):
    anio = client.get("/collection/config").json()["anio"]
    assert client.put("/collection/config/anio", json={"anio": anio + 3}).status_code == 409
    assert client.get("/collection/config").json()["anio"] == anio


def test_anio_fuera_de_rango_da_422(client):
    assert client.put("/collection/config/anio", json={"anio": 1990}).status_code == 422


def test_cobertura_y_foros(client, id_reddit):
    assert isinstance(client.get("/collection/cobertura").json(), dict)
    foros = client.get("/collection/foros", params={"id_sm": id_reddit}).json()
    assert foros and all(f["id_sm"] == id_reddit for f in foros)


def test_alta_edicion_y_baja_de_un_foro(client, id_reddit):
    respuesta = client.post("/collection/foros", json={"id_sm": id_reddit, "external_id_f": nombre_unico("sub")})
    assert respuesta.status_code == 201, respuesta.text
    id_f = respuesta.json()["id_f"]

    assert client.patch(f"/collection/foros/{id_f}", json={"external_id_f": " otro "}).status_code == 200
    foro = next(f for f in client.get("/collection/foros").json() if f["id_f"] == id_f)
    assert foro["external_id_f"] == "otro"

    assert client.delete(f"/collection/foros/{id_f}").status_code == 200
    assert client.delete(f"/collection/foros/{id_f}").status_code == 404


def test_no_se_borra_un_foro_con_mensajes(client):
    foro = max(client.get("/collection/foros").json(), key=lambda f: f["hilos"])
    assert client.delete(f"/collection/foros/{foro['id_f']}").status_code == 409
