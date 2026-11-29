"""La página Evolución: crear una serie, crear las ventanas que faltan, cargar una
serie en Analizar y analizar. Las series y las respuestas de escritura se
simulan; los runs, modelos y pipelines son los de la base de prueba.
"""

import json

import pytest
import requests

from conftest import API_DE_PRUEBA, campo, leer, textos

pytestmark = pytest.mark.api

PAGINA = "pages/Evolucion.py"
PREVIA = {"ventanas": [{"ventana": 1, "desde": "2020-03-02", "hasta": "2020-03-07", "mensajes": 1200},
                       {"ventana": 2, "desde": "2020-03-05", "hasta": "2020-03-10", "mensajes": 1500}],
          "paso": 3, "cubre_hasta": "2020-03-10"}


def _dos_terminados():
    """Dos runs de modelo terminados con fecha de inicio, del más viejo al más nuevo."""
    runs = [r for r in leer("/runs") if r["tipo"] == "modelo" and r["status_r"] == "FINISHED"
            and (r.get("params_r") or {}).get("fecha_inicio")]
    elegidos = sorted(runs, key=lambda r: r["id_r"])[-2:]
    assert len(elegidos) == 2, "la base de prueba necesita dos runs de modelo terminados"
    return [r["id_r"] for r in elegidos]


def _serie(ids, nombre="covid 6-3", total=3):
    config = {"inicio": "2020-03-02", "fin": "2020-03-31", "largo": 6, "superposicion": 3, "id_mdl": 1,
              "params_mi": {"k": 5}, "id_pp": 2, "id_ss": None, "idiomas": ["es"]}
    tareas = [{"id_r": id_r, "ventana": i + 1, "desde": "2020-03-02", "hasta": "2020-03-07",
               "status_r": "FINISHED", "cluster": False} for i, id_r in enumerate(ids)]
    return {"nombre": nombre, "modelo": "LDA", "largo": 6, "superposicion": 3, "config": config,
            "cluster": False, "ventanas_total": total, "terminadas": len(ids),
            "estados": {"FINISHED": len(ids)}, "tareas": tareas}


# ── Nueva serie ──────────────────────────────────────────────────────────────

def test_la_vista_previa_manda_el_periodo_y_las_ventanas(abrir, api):
    api.responder("POST", "/evolucion/series/vista-previa", PREVIA)
    at = abrir(PAGINA)
    at.button(key="evo_nueva_ver").click().run()
    (consulta,) = api.de("POST", "/evolucion/series/vista-previa")
    idiomas = at.multiselect(key="evo_nueva_idiomas").value
    assert consulta == {"inicio": "2020-03-02", "fin": "2020-03-31", "largo": 6, "superposicion": 3,
                        "id_ss": None, "idiomas": idiomas or None, "foros": None}
    assert "2 ventanas" in textos(at)


def test_sin_nombre_no_se_puede_crear_la_serie(abrir, api):
    api.responder("POST", "/evolucion/series/vista-previa", PREVIA)
    at = abrir(PAGINA)
    at.button(key="evo_nueva_ver").click().run()
    assert at.button(key="evo_nueva_crear").disabled
    assert "Poné un nombre a la serie para poder crearla." in textos(at)


def test_crear_la_serie_manda_la_consulta_y_la_configuracion(abrir, api):
    api.responder("POST", "/evolucion/series/vista-previa", PREVIA)
    api.responder("POST", "/evolucion/series", {"nombre": "covid", "creadas": 1, "tareas": [{"id_r": 901}],
                                                 "faltan": 1})
    at = abrir(PAGINA)
    campo(at, "Nombre de la serie").input("  covid  ")
    at.button(key="evo_nueva_ver").click().run()
    at.button(key="evo_nueva_crear").click().run()
    (consulta,) = api.de("POST", "/evolucion/series/vista-previa")
    (pedido,) = api.de("POST", "/evolucion/series")
    assert pedido == {**consulta, "nombre": "covid", "id_mdl": at.selectbox(key="evo_nueva_id_mdl").value,
                      "params_mi": json.loads(at.text_area(key="evo_nueva_params").value),
                      "id_pp": at.selectbox(key="evo_nueva_id_pp").value, "cluster": False, "solo_primera": True}
    assert any("1 tarea(s) creada(s) (#901)" in s.value and "las 1 restantes" in s.value for s in at.success)


def test_un_rechazo_de_la_vista_previa_se_muestra(abrir, api):
    api.responder("POST", "/evolucion/series/vista-previa", {"detail": "Sin mensajes"}, 400)
    at = abrir(PAGINA)
    at.button(key="evo_nueva_ver").click().run()
    assert "Error 400: Sin mensajes" in [e.value for e in at.error]


# ── Series ───────────────────────────────────────────────────────────────────

def test_crear_las_ventanas_que_faltan_repite_la_configuracion(abrir, api, orden_de_dibujo):
    ids = _dos_terminados()
    api.responder("GET", "/evolucion/series", [_serie(ids)])
    api.responder("POST", "/evolucion/series", {"creadas": 1})
    at = abrir(PAGINA)
    at.button(key="evo_resto_covid_6_3").click().run()
    assert api.de("POST", "/evolucion/series") == [{
        "nombre": "covid 6-3", "inicio": "2020-03-02", "fin": "2020-03-31", "largo": 6, "superposicion": 3,
        "id_mdl": 1, "params_mi": {"k": 5}, "id_pp": 2, "id_ss": None, "idiomas": ["es"], "foros": None,
        "cluster": False, "solo_primera": False}]
    assert "toast: Se crearon 1 tareas." in orden_de_dibujo


def test_analizar_esta_serie_elige_sus_ventanas_terminadas(abrir, api):
    ids = _dos_terminados()
    api.responder("GET", "/evolucion/series", [_serie(ids)])
    at = abrir(PAGINA)
    at.button(key="evo_analizar_covid_6_3").click().run()
    assert at.multiselect(key="evo_runs").value == ids


def test_cargar_una_serie_desde_analizar(abrir, api):
    ids = _dos_terminados()
    api.responder("GET", "/evolucion/series", [_serie(ids)])
    at = abrir(PAGINA)
    at.selectbox(key="evo_serie_elegida").set_value("covid 6-3").run()
    assert at.multiselect(key="evo_runs").value == ids


# ── Analizar ─────────────────────────────────────────────────────────────────

def test_analizar_manda_los_runs_en_orden_y_los_parametros(abrir, api):
    ids = _dos_terminados()
    # El análisis de verdad, pedido aparte: la fixture solo intercepta `requests.post`.
    reporte = requests.Session().post(f"{API_DE_PRUEBA}/evolucion/analizar", json={"runs": ids}, timeout=600)
    reporte.raise_for_status()
    api.responder("POST", "/evolucion/analizar", reporte.json())
    at = abrir(PAGINA)
    at.multiselect(key="evo_runs").set_value(list(reversed(ids))).run()
    at.button(key="evo_analizar").click().run()
    assert api.de("POST", "/evolucion/analizar") == [{
        "runs": ids, "metodo": "combinado", "umbral": 0.3, "salto": 1, "filtrar_ruido": True,
        "modo_corrientes": "conectadas"}]
    assert not at.exception, [e.value for e in at.exception]
    assert not at.error, [e.value for e in at.error]
    assert "Cambió la selección" not in textos(at)


def test_con_otros_parametros_los_manda(abrir, api):
    ids = _dos_terminados()
    api.responder("POST", "/evolucion/analizar", {"detail": "x"}, 400)
    at = abrir(PAGINA)
    at.multiselect(key="evo_runs").set_value(ids).run()
    at.radio(key="evo_metodo").set_value("palabras")
    at.slider(key="evo_umbral").set_value(0.5)
    at.slider(key="evo_salto").set_value(0)
    at.toggle(key="evo_ruido").set_value(False).run()
    at.button(key="evo_analizar").click().run()
    assert api.de("POST", "/evolucion/analizar") == [{
        "runs": ids, "metodo": "palabras", "umbral": 0.5, "salto": 0, "filtrar_ruido": False,
        "modo_corrientes": "conectadas"}]
    assert "No se pudo analizar: Error 400: x" in [e.value for e in at.error]


def test_con_un_solo_run_no_se_puede_analizar(abrir):
    at = abrir(PAGINA)
    at.multiselect(key="evo_runs").set_value(_dos_terminados()[:1]).run()
    assert at.button(key="evo_analizar").disabled
    assert "Elegí al menos dos runs para analizar." in textos(at)
