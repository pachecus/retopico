"""La página Comparar: elegir runs, encolar lo que falta o lo de versión vieja, y
lo que llega elegido desde otra página. Los runs y sus fichas son los de la base
de prueba; lo que hace falta para cada caso se simula encima.
"""

import copy

import pytest

from conftest import boton, leer, textos

pytestmark = pytest.mark.api

PAGINA = "pages/Comparar.py"
METODO = "topic_diversity"


def _dos_evaluados():
    """Dos runs de modelo terminados con todas sus evaluaciones terminadas."""
    terminadas = {}
    for ev in leer("/evaluations"):
        if ev["status_ev"] == "FINISHED":
            terminadas.setdefault(ev["id_r"], set()).add(ev["name_em"])
    metodos = {m["name_em"] for m in leer("/evaluation-methods")}
    runs = [r["id_r"] for r in leer("/runs") if r["tipo"] == "modelo" and r["status_r"] == "FINISHED"
            and terminadas.get(r["id_r"]) == metodos]
    assert len(runs) >= 2, "la base de prueba necesita dos runs con todas las evaluaciones"
    return sorted(runs[:2])


def _elegir(at, ids):
    return at.multiselect(key="cmp_runs").set_value([("propio", i) for i in ids]).run()


def test_dos_runs_se_comparan_en_todas_las_pestanas(abrir):
    ids = _dos_evaluados()
    at = _elegir(abrir(PAGINA), ids)
    assert not at.exception, [e.value for e in at.exception]
    assert not at.error, [e.value for e in at.error]
    assert "**2** run(s) · 2 con evaluaciones · 0 importado(s)" in textos(at)
    (tabla,) = [df.value for df in at.dataframe if "Run" in getattr(df.value, "columns", [])][:1]
    assert [r.split(" · ")[0] for r in tabla["Run"]] == [f"#{i}" for i in ids]


def test_evaluar_lo_que_falta_encola_el_metodo_que_no_tiene(abrir, api):
    a, b = _dos_evaluados()
    sin_uno = [ev for ev in leer("/evaluations") if not (ev["id_r"] == a and ev["name_em"] == METODO)]
    api.responder("GET", "/evaluations", sin_uno)
    id_em = next(m["id_em"] for m in leer("/evaluation-methods") if m["name_em"] == METODO)
    at = _elegir(abrir(PAGINA), [a, b])
    boton(at, "Encolar 1").click().run()
    assert api.de("POST", f"/runs/{a}/evaluations") == [{"id_em": id_em, "force": False}]
    assert "Se encoló 1 evaluación." in [s.value for s in at.success]


def test_recalcular_la_version_vieja_fuerza_el_calculo(abrir, api):
    a, b = _dos_evaluados()
    fichas = {i: leer(f"/runs/{i}/exportar/ficha") for i in (a, b)}
    for i, version in ((a, 1), (b, 2)):
        ficha = copy.deepcopy(fichas[i])
        for ev in ficha["evaluations"]:
            if ev["name_em"] == METODO:
                ev["results_ev"]["version"] = version
        api.responder("GET", f"/runs/{i}/exportar/ficha", ficha)
    id_em = next(m["id_em"] for m in leer("/evaluation-methods") if m["name_em"] == METODO)
    at = _elegir(abrir(PAGINA), [a, b])
    assert any(f"Versión de {METODO}" in w.value for w in at.warning)
    at.button(key="cmp_enqueue_outdated").click().run()
    assert api.de("POST", f"/runs/{a}/evaluations") == [{"id_em": id_em, "force": True}]
    assert api.de("POST", f"/runs/{b}/evaluations") == []


def test_un_rechazo_al_encolar_se_muestra_y_no_corta_el_resto(abrir, api):
    a, b = _dos_evaluados()
    otro = "coherence_cv"
    sin_dos = [ev for ev in leer("/evaluations")
               if not (ev["id_r"] == a and ev["name_em"] in (METODO, otro))]
    api.responder("GET", "/evaluations", sin_dos)
    api.responder("POST", f"/runs/{a}/evaluations", {"detail": "Ya está en cola"}, 409)
    at = _elegir(abrir(PAGINA), [a, b])
    boton(at, "Encolar 2").click().run()
    assert len(api.de("POST", f"/runs/{a}/evaluations")) == 2
    errores = [e.value for e in at.error]
    assert sum(e.startswith(f"No se pudo encolar #{a} · `") and e.endswith("Error 409: Ya está en cola")
               for e in errores) == 2, errores


def test_un_run_que_no_carga_queda_afuera(abrir, api):
    a, b = _dos_evaluados()
    api.responder("GET", f"/runs/{a}/exportar/ficha", {"detail": "se rompió"}, 500)
    at = _elegir(abrir(PAGINA), [a, b])
    assert f"No se pudo cargar #{a}: Error 500: se rompió. Ese run queda afuera." in [e.value for e in at.error]
    assert "**1** run(s)" in textos(at)


def test_lo_elegido_en_otra_pagina_llega_elegido(abrir):
    import streamlit as st
    from streamlit.testing.v1 import AppTest

    from conftest import APP

    ids = _dos_evaluados()
    st.cache_data.clear()
    at = AppTest.from_file(APP, default_timeout=120)
    at.session_state["cmp_preselect"] = {"grids": [], "runs": [("propio", i) for i in ids]}
    at.switch_page(PAGINA)
    at.run()
    assert not at.exception, [e.value for e in at.exception]
    assert at.multiselect(key="cmp_runs").value == [("propio", i) for i in ids]
    assert "**2** run(s)" in textos(at)


def test_sin_eleccion_pide_elegir(abrir):
    assert "Elegí al menos una grilla o un run para empezar." in textos(abrir(PAGINA))
