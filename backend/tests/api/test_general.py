"""Endpoints generales: salud, resumen, redes sociales y snapshots."""

import pytest

pytestmark = pytest.mark.db


def test_health_ve_la_base(client):
    assert client.get("/health").json() == {"status": "ok", "database": "connected"}


def test_resumen_cuenta_el_corpus_cargado(client, snapshot_2019):
    resumen = client.get("/resumen").json()
    assert resumen["messages"] == snapshot_2019.msg_qtty_ss
    assert resumen["forum"] == len(client.get("/collection/foros").json())


def test_social_media_lista_las_seis_redes(client):
    redes = client.get("/social-media").json()
    assert len(redes) == 6
    assert {"id_sm", "name_sm", "enabled_sm"} <= set(redes[0])


def test_retirar_y_reactivar_una_red(client):
    red = client.get("/social-media").json()[0]
    try:
        respuesta = client.patch(f"/social-media/{red['id_sm']}", json={"enabled_sm": False})
        assert respuesta.status_code == 200
        assert respuesta.json()["enabled_sm"] is False
        assert "retirada" in respuesta.json()["mensaje"]
    finally:
        client.patch(f"/social-media/{red['id_sm']}", json={"enabled_sm": red["enabled_sm"]})
    actual = next(r for r in client.get("/social-media").json() if r["id_sm"] == red["id_sm"])
    assert actual["enabled_sm"] == red["enabled_sm"]


def test_retirar_una_red_inexistente_da_404(client):
    assert client.patch("/social-media/99999", json={"enabled_sm": False}).status_code == 404


def test_snapshots_incluye_el_2019(client, snapshot_2019):
    snapshots = client.get("/snapshots").json()
    snap = next(s for s in snapshots if s["id_ss"] == snapshot_2019.id_ss)
    assert snap["name_ss"] == "2019"
    assert snap["msg_qtty_ss"] == snapshot_2019.msg_qtty_ss


@pytest.mark.lento
def test_crear_un_snapshot_corta_en_el_ultimo_mensaje(client, snapshot_2019):
    from conftest import nombre_unico

    respuesta = client.post("/snapshots", json={"name_ss": nombre_unico("snap")})
    assert respuesta.status_code == 201, respuesta.text
    nuevo = respuesta.json()
    # La base de prueba sólo tiene el corpus del 2019: el corte nuevo tiene los
    # mismos mensajes. El id puede ser menor que el del 2019, que se fijó en la
    # base real con ids de más arriba (huecos del autoincremento).
    assert nuevo["max_id_m_ss"] <= snapshot_2019.max_id_m_ss
    assert nuevo["msg_qtty_ss"] == snapshot_2019.msg_qtty_ss
