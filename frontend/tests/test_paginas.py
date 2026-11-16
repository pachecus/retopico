"""Las páginas de Streamlit, con `AppTest`: sin navegador, contra la API de prueba.

Cada página tiene que dibujar sin excepciones con los datos reales del 2019,
mostrar lo que corresponde y, si la API se cae, avisarlo en vez de romperse.
Los formularios se prueban con la fixture `api`: lo que mandan se graba y no
llega a la base.
"""

import pytest

from conftest import PAGINAS, boton, campo, leer, textos

pytestmark = pytest.mark.api


@pytest.mark.parametrize("pagina", PAGINAS)
def test_cada_pagina_dibuja_sin_errores(abrir, pagina):
    at = abrir(pagina)
    assert not at.exception, [e.value for e in at.exception]
    assert not at.error, [e.value for e in at.error]
    # La portada no tiene título: lo hace el logo (ver test_portada.py).
    if pagina != "app.py":
        assert at.title, "la página no tiene título"


@pytest.mark.parametrize("pagina", PAGINAS)
def test_cada_pagina_avisa_si_la_api_no_responde(abrir, api_caida, pagina):
    at = abrir(pagina)
    assert not at.exception, [e.value for e in at.exception]
    avisos = " ".join(str(e.value) for e in [*at.error, *at.warning, *at.info])
    assert "No se puede conectar" in avisos or "conectar" in avisos.lower(), avisos[:300]


# ── Lo que muestra cada página ───────────────────────────────────────────────

def test_mensajes_muestra_el_corpus_cargado(abrir):
    resumen = leer("/resumen")
    metricas = {m.label: m.value for m in abrir("pages/Mensajes.py").metric}
    # Con punto de miles, como se escribe en castellano (`ui.numero`).
    assert metricas["Mensajes"] == f"{resumen['messages']:,}".replace(",", ".")
    assert metricas["Threads"] == f"{resumen['thread']:,}".replace(",", ".")


def test_snapshots_lista_el_2019(abrir):
    at = abrir("pages/Snapshots.py")
    tablas = " ".join(df.value.to_string() for df in at.dataframe)
    assert "2019" in textos(at) + tablas


def test_pipelines_cuenta_los_modulos_del_catalogo(abrir):
    metricas = {m.label: m.value for m in abrir("pages/Pipelines.py").metric}
    assert metricas["Módulos registrados"] == str(len(leer("/preprocessing/modules")))


def test_tareas_cuenta_la_cola(abrir):
    runs = leer("/runs")
    metricas = {m.label: m.value for m in abrir("pages/Tareas.py").metric}
    assert metricas["En espera"] == str(sum(r["status_r"] == "READY" for r in runs))


def test_recoleccion_muestra_el_anio_de_la_ventana(abrir):
    metricas = {m.label: m.value for m in abrir("pages/Recoleccion.py").metric}
    assert metricas["Año"] == str(leer("/collection/config")["anio"])


def test_topicos_muestra_la_calidad_del_run(abrir):
    metricas = [m.label for m in abrir("pages/Topicos.py").metric]
    assert any("NPMI" in m for m in metricas) and any("Diversidad" in m for m in metricas)


# ── Formularios ──────────────────────────────────────────────────────────────

def test_snapshot_sin_nombre_no_se_manda(abrir, api):
    at = abrir("pages/Snapshots.py")
    boton(at, "Fijar snapshot").click()
    at.run()
    assert "El nombre es obligatorio." in [e.value for e in at.error]
    assert api.escrituras == []


def test_snapshot_con_nombre_manda_el_pedido(abrir, api):
    api.responder("POST", "/snapshots", {"id_ss": 99, "max_id_m_ss": 1, "msg_qtty_ss": 1143171}, 201)
    at = abrir("pages/Snapshots.py")
    campo(at, "Nombre").input("corte de prueba")
    boton(at, "Fijar snapshot").click()
    at.run()
    assert api.de("POST", "/snapshots") == [{"name_ss": "corte de prueba", "desc_ss": None}]
    assert any("1.143.171" in s.value for s in at.success)


def test_pipeline_sin_nombre_no_se_manda(abrir, api):
    at = abrir("pages/Pipelines.py")
    boton(at, "Crear pipeline").click()
    at.run()
    assert "El nombre del pipeline es obligatorio." in [e.value for e in at.error]
    assert api.de("POST", "/preprocessing/pipelines") == []


def test_pipeline_nuevo_manda_nombre_y_descripcion_recortados(abrir, api):
    api.responder("POST", "/preprocessing/pipelines", {"id_pp": 777}, 201)
    at = abrir("pages/Pipelines.py")
    campo(at, "Nombre del pipeline *").input("  limpieza_v2  ")
    boton(at, "Crear pipeline").click()
    at.run()
    assert api.de("POST", "/preprocessing/pipelines") == [{"name_pp": "limpieza_v2", "desc_pp": None}]
    # Sin pasos elegidos no se manda la secuencia.
    assert api.de("PUT", "/preprocessing/pipelines/777/sequence") == []
    assert any("777" in s.value for s in at.success)


def test_un_error_de_la_api_se_muestra_en_el_formulario(abrir, api):
    api.responder("POST", "/snapshots", {"detail": "No se puede crear un snapshot sobre un corpus vacío"}, 400)
    at = abrir("pages/Snapshots.py")
    campo(at, "Nombre").input("x")
    boton(at, "Fijar snapshot").click()
    at.run()
    assert any("corpus vacío" in e.value for e in at.error)
