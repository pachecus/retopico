"""Endpoints de /mensajes: conteo, muestreo, exportación y estadísticas."""

import csv
import io

import pytest

pytestmark = pytest.mark.db


def test_conteo_del_snapshot_es_el_del_snapshot(client, snapshot_2019):
    total = client.get("/mensajes/conteo", params={"id_ss": snapshot_2019.id_ss}).json()["cantidad"]
    assert total == snapshot_2019.msg_qtty_ss


def test_conteo_por_dia_y_red_suma_el_total_del_dia(client, dia_chico):
    dia = {"fecha_inicio": dia_chico["fecha"], "fecha_fin": dia_chico["fecha"]}
    redes = client.get("/social-media").json()
    por_red = sum(client.get("/mensajes/conteo", params={**dia, "id_sm": r["id_sm"]}).json()["cantidad"]
                  for r in redes)
    assert por_red == dia_chico["cantidad_dia"]


def test_conteo_con_foros(client):
    foro = client.get("/collection/foros").json()[0]
    con_foro = client.get("/mensajes/conteo", params={"foros": [foro["id_f"]]})
    assert con_foro.status_code == 200
    assert con_foro.json()["cantidad"] >= 0


@pytest.mark.parametrize("params", [
    {"fecha_inicio": "2019-05-02", "fecha_fin": "2019-05-01"},
    {"prob_min": 1.5},
    {"prob_min": 0.9, "prob_max": 0.1},
])
def test_filtros_mal_armados_dan_400(client, params):
    for ruta in ("/mensajes/conteo", "/mensajes/muestreo"):
        assert client.get(ruta, params=params).status_code == 400, ruta


def test_muestreo_devuelve_la_cantidad_pedida_con_idioma(client, snapshot_2019):
    filas = client.get("/mensajes/muestreo", params={"id_ss": snapshot_2019.id_ss, "cantidad": 20}).json()
    assert len(filas) == 20
    assert {"idioma", "probabilidad"} <= set(filas[0])


@pytest.mark.parametrize("cantidad", [0, 501])
def test_muestreo_acota_la_cantidad(client, cantidad):
    assert client.get("/mensajes/muestreo", params={"cantidad": cantidad}).status_code == 400


def test_muestreo_respeta_el_idioma(client):
    idiomas = client.get("/mensajes/idiomas").json()["idiomas"]
    assert idiomas, "no hay idiomas detectados en el snapshot"
    idioma = "es" if "es" in idiomas else idiomas[0]
    filas = client.get("/mensajes/muestreo", params={"idiomas": [idioma], "cantidad": 30}).json()
    assert filas and all(f["idioma"] == idioma for f in filas)


def test_exportar_un_dia_trae_todos_sus_mensajes(client, dia_chico):
    respuesta = client.get("/mensajes/exportar", params={
        "fecha_inicio": dia_chico["fecha"], "fecha_fin": dia_chico["fecha"]})
    assert respuesta.status_code == 200
    assert respuesta.headers["content-type"].startswith("text/csv")
    filas = list(csv.DictReader(io.StringIO(respuesta.text)))
    assert len(filas) == dia_chico["cantidad_dia"]
    assert set(filas[0]) == {"id_m", "red_social", "foro", "thread", "fecha", "mensaje", "id_t"}
    assert all(f["fecha"].startswith(dia_chico["fecha"]) for f in filas)


def test_estadisticas_por_anio(client, snapshot_2019):
    filas = client.get("/mensajes/estadisticas/por-anio").json()
    assert {f["anio"] for f in filas} <= {2019, 2020}
    assert sum(f["cantidad"] for f in filas) == snapshot_2019.msg_qtty_ss


def test_estadisticas_por_red_y_por_foro_cierran(client):
    por_red = {f["red_social"]: f["cantidad"] for f in
               client.get("/mensajes/estadisticas/por-red-social").json()}
    redes = {r["name_sm"]: r["id_sm"] for r in client.get("/social-media").json()}
    for nombre, cantidad in por_red.items():
        foros = client.get("/mensajes/estadisticas/por-foro", params={"id_sm": redes[nombre]}).json()
        assert sum(f["cantidad"] for f in foros) == cantidad, nombre


def test_estadisticas_por_foro_pide_la_red(client):
    assert client.get("/mensajes/estadisticas/por-foro").status_code == 422


def test_distribucion_de_probabilidad_suma_el_total(client):
    respuesta = client.get("/mensajes/estadisticas/distribucion-probabilidad").json()
    assert sum(t["cantidad"] for t in respuesta["tramos"]) == respuesta["total"]
    porcentajes = sum(t["porcentaje"] for t in respuesta["tramos"])
    assert porcentajes == pytest.approx(100, abs=0.01)


def test_estadisticas_por_idioma(client):
    filas = client.get("/mensajes/estadisticas/por-idioma").json()
    assert filas
    for fila in filas:
        assert fila["cantidad"] > 0
        assert fila["probabilidad_promedio"] is None or 0 <= fila["probabilidad_promedio"] <= 1
