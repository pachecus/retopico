"""La página Tópicos: calcular evaluaciones, y exportar, importar y quitar la ficha
de un run. Los runs y sus evaluaciones se simulan.
"""

import pytest

from conftest import abrir_bloque, boton, textos

pytestmark = pytest.mark.api

PAGINA = "pages/Topicos.py"
ID = 600
ID_IMPORTADO = 5
RUN = {"id_r": ID, "tipo": "modelo", "status_r": "FINISHED", "is_training_r": True, "modelo": "LDA", "desc_r": "Mi run"}
IMPORTADO = {"id_ir": ID_IMPORTADO, "author_ir": "Ana", "origin_id_r_ir": 12, "model_ir": "BTM", "desc_ir": None}
PIPELINE = {"name_pp": "limpieza", "desc_pp": "Limpia", "steps": [
    {"order_ps": 1, "name_p": "uno", "version_p": "1.0", "params_p": {"a": 1}}]}
FICHA = {"model": {"name_mdl": "LDA", "desc_mdl": "Clásico"}, "model_instance": {"name_mi": "lda_10", "params_mi": {"k": 10}},
         "run": {"id_r": ID, "is_training_r": True, "date_r": "2026-01-01T10:00:00", "desc_r": "Mi run", "params_r": None},
         "snapshot": {"name_ss": "2019", "msg_qtty_ss": 1500, "date_ss": "2026-01-01T09:00:00"},
         "pipeline": PIPELINE, "sources": None, "topics": []}
DETALLE_IMPORTADO = {**IMPORTADO, "origin_date_ir": "2026-01-01T10:00:00", "ficha_ir": FICHA}
METODOS = [{"id_em": n, "name_em": f"metodo_{n}", "desc_em": "Mide algo"} for n in (1, 2, 3, 4)]


def _evaluacion(id_em, estado, resultados=None):
    return {"id_em": id_em, "name_em": f"metodo_{id_em}", "status_ev": estado, "results_ev": resultados}


@pytest.fixture
def pagina(abrir, api):
    def armar(evaluaciones=(), runs=(RUN,), importados=()):
        for ruta, cuerpo in {"/runs": list(runs), "/runs-importados": list(importados),
                             "/evaluation-methods": METODOS, f"/runs/{ID}/evaluations": list(evaluaciones),
                             f"/runs/{ID}/exportar/ficha": FICHA,
                             f"/runs-importados/{ID_IMPORTADO}": DETALLE_IMPORTADO,
                             f"/runs-importados/{ID_IMPORTADO}/evaluations": list(evaluaciones)}.items():
            api.respuestas.setdefault(("GET", ruta), (200, cuerpo))
        return abrir(PAGINA)
    return armar


def _pestana(at, etiqueta):
    """La página dibuja sólo la pestaña abierta (`on_change="rerun"`): se abre por su key."""
    return abrir_bloque(at, "topicos_pestana", etiqueta)


def _elegir_importado(at):
    return at.selectbox(key="topicos_run").set_value((True, ID_IMPORTADO)).run()


# ── Las evaluaciones ─────────────────────────────────────────────────────────

@pytest.mark.parametrize("evaluacion, etiqueta, force", [
    (None, "Calcular", False),
    (_evaluacion(1, "ERROR", {"error": "falló"}), "Reintentar", False),
    (_evaluacion(1, "FINISHED", {"global": {"value": 0.5}}), "Recalcular", True),
])
def test_el_boton_de_cada_metodo_depende_de_su_estado(pagina, api, evaluacion, etiqueta, force):
    at = pagina([evaluacion] if evaluacion else [])
    assert at.button(key=f"eval_{ID}_1").label == etiqueta
    at.button(key=f"eval_{ID}_1").click().run()
    assert api.de("POST", f"/runs/{ID}/evaluations") == [{"id_em": 1, "force": force}]


@pytest.mark.parametrize("estado", ["READY", "RUNNING"])
def test_lo_que_esta_corriendo_no_se_puede_relanzar(pagina, estado):
    assert f"eval_{ID}_1" not in [b.key for b in pagina([_evaluacion(1, estado)]).button]


def test_el_rechazo_al_calcular_se_muestra(pagina, api):
    api.responder("POST", f"/runs/{ID}/evaluations", {"detail": "No se puede"}, 409)
    at = pagina()
    at.button(key=f"eval_{ID}_1").click().run()
    assert "Error 409: No se puede" in [e.value for e in at.error]


def test_cada_resultado_se_resume_en_una_linea(pagina):
    pantalla = textos(pagina([
        _evaluacion(1, "FINISHED", {"global": {"value": 0.25}}),
        _evaluacion(2, "FINISHED", {"global": {"messages": 1500}}),
        _evaluacion(3, "FINISHED", {"global": {"otra": "cosa"}}),
        _evaluacion(4, "ERROR", {"error": "falló"}),
    ]))
    assert "**0.25**" in pantalla
    assert "1.500 mensajes" in pantalla
    assert "{'otra': 'cosa'}" in pantalla
    assert ":red[error: falló]" in pantalla


def test_al_terminar_lo_pendiente_se_refresca_toda_la_pagina(pagina, api):
    at = pagina([_evaluacion(1, "RUNNING")])
    assert at.session_state[f"_pending_{(False, ID)}"] == {1}
    api.responder("GET", f"/runs/{ID}/evaluations", [_evaluacion(1, "FINISHED", {"global": {"value": 0.5}})])
    at.run()
    assert not at.exception
    assert at.session_state[f"_pending_{(False, ID)}"] == set()
    assert "**0.5**" in textos(at)


def test_sin_metodos_en_el_catalogo_lo_dice(pagina, api):
    api.responder("GET", "/evaluation-methods", [])
    assert any("El catálogo de métodos está vacío." in i.value for i in pagina().info)


def test_si_los_metodos_no_cargan_se_muestra_el_error(pagina, api):
    api.responder("GET", "/evaluation-methods", {"detail": "se rompió"}, 500)
    assert "Error 500: se rompió" in [e.value for e in pagina().error]


def test_la_guia_avisa_de_los_metodos_que_no_tiene(pagina):
    pantalla = textos(_pestana(pagina(), "Guía de métricas"))
    assert ":gray-badge[:material/help: Sin entrada en la guía todavía]" in pantalla
    assert "- `metodo_1`: Mide algo" in pantalla


# ── Cómo se hizo ─────────────────────────────────────────────────────────────

def test_la_ficha_cuenta_como_se_hizo_el_run(pagina):
    at = _pestana(pagina(), "Cómo se hizo")
    pantalla = textos(at)
    # La receta: una tarjeta por etapa, del corpus al resultado.
    assert "#### :blue[Snapshot «2019»]" in pantalla
    assert "#### :violet[LDA]" in pantalla
    assert "lda_10  \nentrenamiento" in pantalla
    # El detalle, debajo.
    assert "Snapshot «2019» · 1.500 mensajes · cortado el 2026-01-01 09:00." in pantalla
    assert ":orange-badge[:material/cleaning_services: Preprocesamiento] **limpieza**" in pantalla
    assert ":violet-badge[:material/model_training: Modelo] **LDA**" in pantalla
    assert "Clásico. Instancia «lda_10»." in pantalla
    assert ":orange-badge[1] uno :gray[v1.0]" in [e.label for e in at.expander]
    assert "Este run es el que entrenó la instancia." in pantalla


def test_una_inferencia_muestra_el_run_que_la_entreno(pagina, api):
    entreno = {"run": {"id_r": 40, "is_training_r": True}, "snapshot": None, "pipeline": PIPELINE}
    api.responder("GET", f"/runs/{ID}/exportar/ficha", {**FICHA, "run": {**FICHA["run"], "is_training_r": False},
                                                        "training_run": entreno})
    at = _pestana(pagina(), "Cómo se hizo")
    pantalla = textos(at)
    assert "lda_10  \ninferencia" in pantalla
    assert "Run que entrenó la instancia: #40" in [e.label for e in at.expander]
    assert "Sin snapshot: corrió contra todo lo que había en la base." in pantalla
    assert "Este run es el que entrenó la instancia." not in pantalla


def test_sin_ficha_queda_lo_que_trae_el_listado(pagina, api):
    api.responder("GET", f"/runs/{ID}/exportar/ficha", {"detail": "Sin evaluaciones"}, 404)
    api.responder("GET", "/runs", [{**RUN, "date_r": "2026-01-01T10:00:00", "instancia": "lda_10",
                                    "pipeline": "limpieza", "snapshot": "2019"}])
    pantalla = textos(_pestana(pagina(), "Cómo se hizo"))
    assert "**Run #600** · entrenamiento · 2026-01-01 10:00" in pantalla
    assert "**Modelo:** LDA · instancia «lda_10»" in pantalla
    assert "**Snapshot:** 2019" in pantalla


def test_sin_ficha_explica_de_donde_sale_el_detalle(pagina, api):
    api.responder("GET", f"/runs/{ID}/exportar/ficha", {"detail": "Sin evaluaciones"}, 404)
    assert any("sale de la ficha del run" in i.value for i in _pestana(pagina(), "Cómo se hizo").info)


# ── Elegir un run ────────────────────────────────────────────────────────────

def test_sin_runs_lo_dice_y_deja_importar(pagina):
    at = pagina(runs=[])
    assert any("Todavía no hay runs de modelo terminados." in i.value for i in at.info)
    assert "importar_ficha" in [b.key for b in at.button]
    assert "Elegí un run propio para exportar su ficha." in [c.value for c in at.caption]


def test_si_los_runs_no_cargan_se_muestra_y_no_sigue(pagina, api):
    api.responder("GET", "/runs", {"detail": "se rompió"}, 500)
    at = pagina()
    assert "Error 500: se rompió" in [e.value for e in at.error]
    assert not at.selectbox


def test_una_base_sin_importados_sigue_viendo_sus_runs(pagina, api):
    api.responder("GET", "/runs-importados", {"detail": "No existe la tabla"}, 500)
    at = pagina()
    assert any("No se pudieron leer los runs importados" in w.value for w in at.warning)
    assert at.selectbox(key="topicos_run").value == (False, ID)


def test_si_las_evaluaciones_del_run_no_cargan_se_muestra_y_no_sigue(pagina, api):
    api.responder("GET", f"/runs/{ID}/evaluations", {"detail": "se rompió"}, 500)
    assert "Error 500: se rompió" in [e.value for e in pagina().error]


# ── Exportar la ficha ────────────────────────────────────────────────────────

def test_preparar_la_ficha_habilita_la_descarga(pagina, api):
    at = pagina()
    at.button(key=f"prep_ficha_{ID}").click().run()
    assert at.session_state[f"ficha_run_{ID}"] == str(FICHA).encode()


def test_si_la_ficha_falla_se_muestra_y_descarta_la_anterior(pagina, api):
    at = pagina()
    at.button(key=f"prep_ficha_{ID}").click().run()
    api.responder("GET", f"/runs/{ID}/exportar/ficha", {"detail": "Sin evaluaciones"}, 404)
    at.button(key=f"prep_ficha_{ID}").click().run()
    assert "Error 404: Sin evaluaciones" in [e.value for e in at.error]
    assert f"ficha_run_{ID}" not in at.session_state


# ── Importar una ficha ───────────────────────────────────────────────────────

def test_sin_archivo_no_se_puede_importar(pagina):
    assert pagina().button(key="importar_ficha").disabled


@pytest.mark.parametrize("creado, texto", [(True, "importado"), (False, "actualizado")])
def test_importar_deja_elegido_el_run_y_muestra_los_avisos(pagina, api, archivo_subido, creado, texto):
    api.responder("POST", "/runs-importados", {"id_ir": ID_IMPORTADO, "author_ir": "Ana", "creado": creado,
                                               "avisos": ["Falta un método"]})
    api.despues_de("POST", "/runs-importados", lambda: api.responder("GET", "/runs-importados", [IMPORTADO]))
    at = pagina()
    at.button(key="importar_ficha").click().run()
    assert ("POST", "/runs-importados", None) in api.escrituras
    assert f"Run de **Ana** {texto}." in [s.value for s in at.success]
    assert "Falta un método" in [w.value for w in at.warning]
    assert at.selectbox(key="topicos_run").value == (True, ID_IMPORTADO)


def test_el_rechazo_al_importar_se_muestra(pagina, api, archivo_subido):
    api.responder("POST", "/runs-importados", {"detail": "Ficha inválida"}, 400)
    at = pagina()
    at.button(key="importar_ficha").click().run()
    assert "Error 400: Ficha inválida" in [e.value for e in at.error]


# ── Un run importado ─────────────────────────────────────────────────────────

def test_un_run_importado_es_de_solo_lectura(pagina):
    at = _elegir_importado(pagina([_evaluacion(1, "FINISHED", {"global": {"value": 0.5}})], importados=[IMPORTADO]))
    assert any("Run importado de **Ana**: su run #12 del 2026-01-01 10:00:00." in i.value for i in at.info)
    assert not [b.key for b in at.button if (b.key or "").startswith("eval_")]
    assert "Elegí un run propio para exportar su ficha." in [c.value for c in at.caption]


def test_si_el_importado_no_carga_se_muestra_y_no_sigue(pagina, api):
    at = pagina(importados=[IMPORTADO])
    api.responder("GET", f"/runs-importados/{ID_IMPORTADO}", {"detail": "No está"}, 404)
    assert "Error 404: No está" in [e.value for e in _elegir_importado(at).error]


def test_quitar_un_importado_pide_confirmacion_y_se_puede_cancelar(pagina, api):
    at = _elegir_importado(pagina(importados=[IMPORTADO]))
    at.button(key=f"delete_imported_{ID_IMPORTADO}").click().run()
    assert any("¿Quitar este run importado?" in w.value for w in at.warning)
    assert api.escrituras == []
    at.button(key=f"delete_imported_no_{ID_IMPORTADO}").click().run()
    assert f"confirm_delete_imported_{ID_IMPORTADO}" not in at.session_state
    assert api.escrituras == []


def test_quitar_un_importado_vuelve_a_un_run_propio(pagina, api):
    at = _elegir_importado(pagina(importados=[IMPORTADO]))
    api.despues_de("DELETE", f"/runs-importados/{ID_IMPORTADO}", lambda: api.responder("GET", "/runs-importados", []))
    at.button(key=f"delete_imported_{ID_IMPORTADO}").click().run()
    at.button(key=f"delete_imported_yes_{ID_IMPORTADO}").click().run()
    assert ("DELETE", f"/runs-importados/{ID_IMPORTADO}", None) in api.escrituras
    assert at.selectbox(key="topicos_run").value == (False, ID)


def test_el_rechazo_al_quitar_se_muestra(pagina, api):
    api.responder("DELETE", f"/runs-importados/{ID_IMPORTADO}", {"detail": "No se puede"}, 409)
    at = _elegir_importado(pagina(importados=[IMPORTADO]))
    at.button(key=f"delete_imported_{ID_IMPORTADO}").click().run()
    at.button(key=f"delete_imported_yes_{ID_IMPORTADO}").click().run()
    assert "Error 409: No se puede" in [e.value for e in at.error]
