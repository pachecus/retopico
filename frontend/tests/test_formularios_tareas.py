"""La página Tareas: el formulario de encolar, las acciones de la cola, el log y
los pasos del cluster.

La cola se simula, porque cada caso depende del estado de la tarea. Los catálogos
del formulario (snapshots, pipelines, idiomas, foros) son los de la API de prueba.
"""

from datetime import date

import pytest

from components import tareas
from conftest import abrir_bloque, boton, leer, textos

pytestmark = pytest.mark.api

PAGINA = "pages/Tareas.py"
ID = 501


def _run(status="READY", tipo="preprocesamiento", params=None, **extra):
    return {"id_r": ID, "status_r": status, "tipo": tipo, "desc_r": "Mi tarea", "pipeline": "limpieza",
            "snapshot": "2019", "id_ss": 7, "id_pp": 1, "id_mi": None, "params_r": params, "date_r": None, **extra}


def _instancia(id_mi=801, **extra):
    return {"id_mi": id_mi, "name_mi": "Simulada", "name_mdl": "Modelo", "trainable_mdl": True, **extra}


@pytest.fixture
def cola(abrir, api):
    """La página con esas tareas en la cola."""
    def armar(*runs):
        api.responder("GET", "/runs", list(runs))
        return abrir(PAGINA)
    return armar


def _encolar(at, nombre="Mi tarea"):
    at.text_input(key="nueva_tarea_desc").set_value(nombre)
    return boton(at, "Encolar").click().run()


# ── Encolar ──────────────────────────────────────────────────────────────────

def test_la_tarea_minima_manda_solo_lo_obligatorio(cola, api):
    api.responder("POST", "/runs", {"id_r": 55}, 201)
    at = _encolar(cola(), "  Corrida de prueba  ")
    assert api.de("POST", "/runs") == [{
        "id_pp": at.selectbox(key="nueva_tarea_id_pp").value, "id_ss": None, "id_mi": None,
        "desc_r": "Corrida de prueba", "params_r": None, "is_training_r": False, "for_cluster": False,
    }]
    assert any("#55" in s.value and "encolada" in s.value for s in at.success)


def test_todos_los_filtros_llegan_a_lo_que_se_manda(cola, api):
    api.responder("POST", "/runs", {"id_r": 56}, 201)
    id_ss = leer("/snapshots")[0]["id_ss"]
    at = cola()
    at.selectbox(key="nueva_tarea_id_ss").set_value(id_ss)
    at.date_input(key="nueva_tarea_fecha_inicio").set_value(date(2019, 3, 1))
    at.date_input(key="nueva_tarea_fecha_fin").set_value(date(2019, 3, 31))
    idiomas = at.multiselect(key="nueva_tarea_idiomas")
    idioma = next(o for o in idiomas.options if o != "sin detectar")
    idiomas.set_value([idioma])
    at.slider(key="nueva_tarea_prob").set_value((0.5, 1.0))
    at.toggle(key="nueva_tarea_cluster").set_value(True).run()

    # Se descarta una red entera con su casilla.
    casilla = next(c for c in at.checkbox if (c.key or "").startswith("nueva_tarea_red_"))
    casilla.uncheck().run()
    excluidos = at.session_state["nueva_tarea_foros_excluidos"]
    assert excluidos
    _encolar(at)

    enviado = api.de("POST", "/runs")[0]
    assert enviado["id_ss"] == id_ss and enviado["for_cluster"] is True
    params = enviado["params_r"]
    assert (params["fecha_inicio"], params["fecha_fin"]) == ("2019-03-01", "2019-03-31")
    assert params["idiomas"] == [idioma]
    assert (params["prob_min"], params["prob_max"]) == (0.5, 1.0)
    assert params["foros"] and not set(params["foros"]) & excluidos   # lo descartado no se manda
    assert any("lista para el cluster" in s.value for s in at.success)


def test_sin_nombre_no_se_encola(cola, api):
    at = _encolar(cola(), "   ")
    assert "El nombre de la tarea es obligatorio." in [e.value for e in at.error]
    assert api.de("POST", "/runs") == []


def test_las_fechas_al_reves_no_se_encolan(cola, api):
    at = cola()
    at.date_input(key="nueva_tarea_fecha_inicio").set_value(date(2019, 5, 1))
    at.date_input(key="nueva_tarea_fecha_fin").set_value(date(2019, 1, 1)).run()
    assert "'Desde' no puede ser posterior a 'Hasta'." in [e.value for e in at.error]
    _encolar(at)
    assert api.de("POST", "/runs") == []


def test_sin_fuentes_avisa_y_no_se_encola(cola, api):
    at = cola()
    for casilla in [c for c in at.checkbox if (c.key or "").startswith("nueva_tarea_red_")]:
        casilla.uncheck()
    at.run()
    assert any("No hay ninguna fuente incluida" in w.value for w in at.warning)
    _encolar(at)
    assert "Incluí al menos un foro: sin fuentes la tarea no tendría mensajes." in [e.value for e in at.error]
    assert api.de("POST", "/runs") == []
    # Y el botón de "Incluir todas" vuelve atrás.
    at.button(key="nueva_tarea_fuentes_todas").click().run()
    assert not at.session_state["nueva_tarea_foros_excluidos"]


def test_el_conteo_describe_los_filtros_elegidos(cola):
    at = cola()
    assert ":gray[en el corpus completo (sin filtros)]" in textos(at)
    at.date_input(key="nueva_tarea_fecha_inicio").set_value(date(2019, 3, 1))
    at.slider(key="nueva_tarea_prob").set_value((0.5, 1.0)).run()
    assert ":gray[en el corpus completo dentro de ese rango de fechas y con ese filtro de idioma]" in textos(at)


def test_si_el_conteo_falla_avisa_pero_deja_seguir(cola, api):
    # El conteo sin filtros se simula; cualquier otro iría a la API de verdad.
    api.responder("GET", "/mensajes/conteo?", {"detail": "se rompió"}, 500)
    at = cola()
    assert any("No se pudo calcular el conteo" in w.value for w in at.warning)


def test_el_error_al_encolar_se_muestra(cola, api):
    api.responder("POST", "/runs", {"detail": "Pipeline inválido"}, 400)
    at = _encolar(cola())
    assert "Error 400: Pipeline inválido" in [e.value for e in at.error]


def test_sin_pipelines_avisa_que_hay_que_crear_uno(cola, api):
    api.responder("GET", "/preprocessing/pipelines", [])
    assert any("No hay ningún pipeline" in w.value for w in cola().warning)


def test_encolar_sin_pipelines_avisa_y_no_manda_nada(cola, api):
    api.responder("GET", "/preprocessing/pipelines", [])
    at = _encolar(cola())
    assert not at.exception
    assert "Hace falta un pipeline de preprocesamiento para encolar la tarea." in [e.value for e in at.error]
    assert api.de("POST", "/runs") == []


# ── Qué tarea genera cada instancia ──────────────────────────────────────────

@pytest.mark.parametrize("instancia, entrena, texto", [
    (_instancia(), True, "nunca fue entrenada"),
    (_instancia(has_training_run=True), False, "ya fue entrenada"),
    (_instancia(trainable_mdl=False), False, None),
])
def test_entrenar_o_inferir_depende_de_la_instancia(cola, api, instancia, entrena, texto):
    api.responder("GET", "/model-instances", [instancia])
    at = cola()
    at.selectbox(key="sb_id_mi_tareas").set_value(801).run()
    if texto:
        assert any(texto in i.value for i in at.info)
    _encolar(at)
    enviado = api.de("POST", "/runs")[0]
    assert (enviado["id_mi"], enviado["is_training_r"]) == (801, entrena)


@pytest.mark.parametrize("extra, texto", [
    ({"modelo_en_pc": "m.zip"}, "está en tu PC"),
    ({"entrenada_en_cluster": True}, "está en el cluster"),
])
def test_avisa_donde_esta_el_modelo_ya_entrenado(cola, api, extra, texto):
    api.responder("GET", "/model-instances", [_instancia(has_training_run=True, run_entrenamiento=40, **extra)])
    at = cola()
    at.selectbox(key="sb_id_mi_tareas").set_value(801).run()
    assert any(texto in c.value and "#40" in c.value for c in at.caption)


# ── Acciones de la cola ──────────────────────────────────────────────────────

def _botones_de(at):
    return [b.label for b in at.button if (b.key or "").endswith(f"_{ID}")]


@pytest.mark.parametrize("run, botones", [
    (_run("READY"), ["Interrumpir", "Duplicar"]),
    (_run("RUNNING"), ["Duplicar"]),
    (_run("ERROR"), ["Reintentar", "Borrar", "Duplicar"]),
    (_run("INTERRUPTED"), ["Reintentar", "Borrar", "Duplicar"]),
])
def test_las_acciones_dependen_del_estado(cola, run, botones):
    assert _botones_de(cola(run)) == botones


@pytest.mark.parametrize("estado, clave, ruta", [
    ("READY", "interrupt", "interrupt"),
    ("ERROR", "retry", "reintentar"),
])
def test_interrumpir_y_reintentar(cola, api, estado, clave, ruta):
    at = cola(_run(estado))
    at.button(key=f"{clave}_{ID}").click().run()
    assert api.de("POST", f"/runs/{ID}/{ruta}") == [{}]
    assert not at.exception


@pytest.mark.parametrize("estado, clave, ruta", [
    ("READY", "interrupt", "interrupt"),
    ("ERROR", "retry", "reintentar"),
])
def test_el_error_de_una_accion_se_muestra(cola, api, estado, clave, ruta):
    api.responder("POST", f"/runs/{ID}/{ruta}", {"detail": "No se puede"}, 409)
    at = cola(_run(estado))
    at.button(key=f"{clave}_{ID}").click().run()
    assert "Error 409: No se puede" in [e.value for e in at.error]


def test_borrar_pide_confirmacion_y_se_puede_cancelar(cola, api):
    at = cola(_run("ERROR"))
    at.button(key=f"delete_{ID}").click().run()
    assert any("¿Borrar la tarea" in w.value for w in at.warning)
    assert api.escrituras == []

    at.button(key=f"delete_no_{ID}").click().run()
    # `st.rerun` deja en el árbol de AppTest lo de la pasada anterior: se vuelve a correr.
    at.run()
    assert f"delete_yes_{ID}" not in [b.key for b in at.button]
    assert api.escrituras == []


def test_borrar_confirmado_manda_el_delete(cola, api):
    at = cola(_run("ERROR"))
    at.button(key=f"delete_{ID}").click().run()
    at.button(key=f"delete_yes_{ID}").click().run()
    assert ("DELETE", f"/runs/{ID}", None) in api.escrituras


def test_el_rechazo_al_borrar_se_muestra(cola, api):
    api.responder("DELETE", f"/runs/{ID}", {"detail": "Tiene tópicos"}, 409)
    at = cola(_run("ERROR"))
    at.button(key=f"delete_{ID}").click().run()
    at.button(key=f"delete_yes_{ID}").click().run()
    assert "Error 409: Tiene tópicos" in [e.value for e in at.error]


def test_duplicar_precarga_el_formulario(cola):
    snapshot = leer("/snapshots")[0]["id_ss"]
    params = {"fecha_inicio": "2019-03-01", "fecha_fin": "2019-03-31", "prob_min": 0.5, "prob_max": 0.9,
              "idiomas": ["no-existe"], "foros": [], "cluster": True}
    at = cola(_run("ERROR", params=params, id_ss=snapshot))
    at.button(key=f"duplicate_{ID}").click().run()

    assert not at.exception
    assert at.selectbox(key="nueva_tarea_id_ss").value == snapshot
    assert at.date_input(key="nueva_tarea_fecha_inicio").value == date(2019, 3, 1)
    assert at.date_input(key="nueva_tarea_fecha_fin").value == date(2019, 3, 31)
    assert at.slider(key="nueva_tarea_prob").value == (0.5, 0.9)
    assert at.multiselect(key="nueva_tarea_idiomas").value == []   # el idioma que ya no existe se descarta
    assert at.toggle(key="nueva_tarea_cluster").value is True
    assert at.text_input(key="nueva_tarea_desc").value == "Mi tarea (copia)"
    assert at.session_state["nueva_tarea_foros_excluidos"]         # con `foros` vacío, quedan todos afuera


def test_duplicar_sin_filtro_de_foros_no_excluye_ninguno(cola):
    at = cola(_run("ERROR", id_ss=None))
    at.button(key=f"duplicate_{ID}").click().run()
    assert at.session_state["nueva_tarea_foros_excluidos"] == set()
    assert at.selectbox(key="nueva_tarea_id_ss").value is None


# ── Lo que muestra la cola ───────────────────────────────────────────────────

def test_la_cola_cuenta_por_estado_y_separa_lo_del_cluster(cola):
    at = cola(_run("READY", id_r=1), _run("RUNNING", id_r=2), _run("ERROR", id_r=3), _run("FINISHED", id_r=4),
              _run("INTERRUPTED", params={"cluster": True}, id_r=5))
    metricas = {m.label: m.value for m in at.metric}
    assert metricas["En espera"] == "1" and metricas["Ejecutando"] == "1"
    assert metricas["En el cluster"] == "1"
    assert metricas["Con error o cortadas"] == "1"   # la del cluster está esperando, no cortada
    assert metricas["Terminadas"] == "1"


def test_la_tarjeta_resume_los_filtros_de_la_tarea(cola):
    params = {"idiomas": ["es", "pt"], "prob_min": 0.5, "prob_max": 0.9, "cluster": True}
    pantalla = textos(cola(_run("READY", params=params)))
    assert "es, pt (confianza 0.50–0.90)" in pantalla
    assert ":violet-badge[:material/dns: cluster]" in pantalla


def test_ocultar_terminadas_es_el_default_y_se_puede_sacar(cola):
    at = cola(_run("FINISHED"))
    assert "No hay tareas activas ahora mismo." in [c.value for c in at.caption]
    assert "No hay tareas activas para inspeccionar." in [c.value for c in at.caption]
    at.toggle(key="cola_ocultar_terminadas").set_value(False).run()
    assert f"duplicate_{ID}" in [b.key for b in at.button]


def test_cola_vacia(cola):
    at = cola()
    assert any("No hay tareas todavía" in i.value for i in at.info)
    assert "No hay tareas para inspeccionar." in [c.value for c in at.caption]


def test_si_la_cola_no_carga_se_muestra_el_error(abrir, api):
    api.responder("GET", "/runs", {"detail": "se rompió"}, 500)
    assert "Error 500: se rompió" in [e.value for e in abrir(PAGINA).error]


# ── Progreso y log ───────────────────────────────────────────────────────────

@pytest.mark.parametrize("segundos, texto", [(42, "42 s"), (120, "2 min"), (3 * 3600 + 600, "3 h 10 min")])
def test_duracion_legible(segundos, texto):
    assert tareas._duration(segundos) == texto


def _progreso(at):
    return at.get("progress")[0].proto


def test_progreso_con_fraccion_muestra_la_barra(cola, api):
    api.responder("GET", f"/runs/{ID}/progress", {
        "phase": "Limpieza", "done": 1500, "total": 3000, "unit": "mensajes", "eta_secs": 120, "elapsed_secs": 42,
        "fraction": 0.5})
    barra = _progreso(cola(_run("RUNNING")))
    assert barra.value == 50
    assert barra.text == "**Limpieza** · 1.500 de 3.000 mensajes · ~2 min restantes de esta fase · total 42 s"


def test_progreso_sin_fraccion_muestra_cuanto_lleva(cola, api):
    api.responder("GET", f"/runs/{ID}/progress", {"phase": "Gibbs", "phase_elapsed_secs": 120})
    assert ":material/hourglass_empty: **Gibbs** · en esta fase hace 2 min" in [c.value for c in cola(_run("RUNNING")).caption]


@pytest.mark.parametrize("respuesta", [{}, {"phase": "Fin", "finished": True}])
def test_sin_fase_o_terminado_no_dibuja_barra(cola, api, respuesta):
    api.responder("GET", f"/runs/{ID}/progress", respuesta)
    assert not cola(_run("RUNNING")).get("progress")


def test_si_el_progreso_falla_lo_dice(cola, api):
    api.responder("GET", f"/runs/{ID}/progress", {"detail": "se rompió"}, 500)
    assert any("No se pudo leer el progreso" in c.value for c in cola(_run("RUNNING")).caption)


def test_el_log_muestra_las_lineas_de_la_tarea(cola, api):
    api.responder("GET", f"/runs/{ID}/log", {"lineas": [
        {"ts": "2026-01-01T10:00:00.000", "level": "INFO", "event": "arranco", "lote": 3}]})
    pantalla = textos(cola(_run("READY")))
    assert "arranco" in pantalla and "lote=3" in pantalla


def test_el_log_de_una_tarea_sin_arrancar_lo_explica(cola, api):
    api.responder("GET", f"/runs/{ID}/log", {"detail": "No hay log"}, 404)
    assert any("todavía no arrancó" in c.value for c in cola(_run("READY")).caption)


def test_si_el_log_falla_se_muestra_el_error(cola, api):
    api.responder("GET", f"/runs/{ID}/log", {"detail": "se rompió"}, 500)
    assert "Error 500: se rompió" in [e.value for e in cola(_run("READY")).error]


# ── Los pasos del cluster ────────────────────────────────────────────────────

ESPERANDO = _run("INTERRUPTED", "modelo", {"cluster": True}, id_mi=801)


def _en_el_cluster(at):
    """Abre el grupo de las que esperan el cluster: cerrado, no arma sus tarjetas."""
    return abrir_bloque(at, "cola_cluster_abierto")


def _preparar(at):
    return at.button(key=f"preparar_{ID}").click().run()


def _cobertura(api, total=100, faltan=40):
    api.responder("GET", f"/runs/{ID}/cobertura", {"total": total, "faltan": faltan, "completo": faltan == 0})


def test_una_tarea_del_cluster_no_se_puede_reintentar(cola):
    botones = _botones_de(_en_el_cluster(cola(ESPERANDO)))
    assert "Duplicar" in botones and "Reintentar" not in botones


def test_preparar_explica_que_corre_el_cluster(cola, api, monkeypatch):
    monkeypatch.setenv("CLUSTER_USUARIO", "ana")
    _cobertura(api)
    at = _preparar(_en_el_cluster(cola(ESPERANDO)))
    pantalla = textos(at)
    assert "Faltan preprocesar 40 de 100 mensajes, así que el cluster preprocesa y después corre el modelo." in pantalla
    assert any("ana@" in c.value for c in at.code)
    assert not any("Falta tu usuario" in w.value for w in at.warning)


def test_sin_usuario_configurado_avisa_y_deja_el_marcador(cola, api, monkeypatch):
    monkeypatch.delenv("CLUSTER_USUARIO", raising=False)
    _cobertura(api)
    at = _preparar(_en_el_cluster(cola(ESPERANDO)))
    assert any("Falta tu usuario del cluster" in w.value for w in at.warning)
    assert any("<tu_usuario>@" in c.value for c in at.code)


@pytest.mark.parametrize("run, total, faltan, aviso", [
    (ESPERANDO, 0, 0, "no hay nada para correr."),
    (_run("INTERRUPTED", params={"cluster": True}), 100, 0, "ya están preprocesados: no hay nada"),
    (ESPERANDO, 100, 0, "en el cluster corre solo el modelo."),
])
def test_lo_que_ya_esta_hecho_no_se_vuelve_a_mandar(cola, api, run, total, faltan, aviso):
    _cobertura(api, total, faltan)
    assert aviso in textos(_preparar(_en_el_cluster(cola(run))))


def test_si_preparar_falla_se_muestra_el_error(cola, api):
    api.responder("GET", f"/runs/{ID}/cobertura", {"detail": "se rompió"}, 500)
    assert "Error 500: se rompió" in [e.value for e in _preparar(_en_el_cluster(cola(ESPERANDO))).error]


def test_inferir_con_un_modelo_que_no_esta_en_esta_pc_lo_avisa(cola):
    run = {**ESPERANDO, "run_entrenamiento": 40, "entrenamiento_en_cluster": False}
    at = _en_el_cluster(cola(run))
    assert any("no está en esta" in w.value for w in at.warning)
    assert f"preparar_{ID}" not in [b.key for b in at.button]


def test_inferir_con_el_modelo_en_esta_pc_incluye_subirlo(cola, api):
    _cobertura(api)
    run = {**ESPERANDO, "run_entrenamiento": 40, "entrenamiento_en_cluster": False, "modelo_en_pc": "modelo.zip"}
    assert "el que subiste recién" in textos(_preparar(_en_el_cluster(cola(run))))


def test_importar_un_resultado_intermedio_deja_la_tarea_abierta(cola, api, archivo_subido):
    _cobertura(api)
    api.responder("POST", f"/runs/{ID}/importar", {"status_r": "INTERRUPTED", "mensaje": "CSV cargado"})
    at = _preparar(_en_el_cluster(cola(ESPERANDO)))
    at.button(key=f"importar_csv_{ID}").click().run()
    assert ("POST", f"/runs/{ID}/importar", None) in api.escrituras
    at.run()
    # Ya no se ofrece el CSV, y el `.zip` que estaba bloqueado se puede subir.
    assert f"importar_csv_{ID}" not in [b.key for b in at.button]
    assert not at.button(key=f"importar_modelo_{ID}").disabled


def test_importar_el_csv_confirma_que_se_cargo(cola, api, archivo_subido):
    _cobertura(api)
    api.responder("POST", f"/runs/{ID}/importar", {"status_r": "INTERRUPTED", "mensaje": "CSV cargado"})
    at = _preparar(_en_el_cluster(cola(ESPERANDO)))
    at.button(key=f"importar_csv_{ID}").click().run()
    at.run()     # que el aviso sea de esta pasada y no un resto del rerun
    assert [s.value for s in at.success].count("CSV cargado") == 1


def test_importar_lo_ultimo_avisa_arriba_de_la_cola(cola, api, archivo_subido):
    _cobertura(api, faltan=0)
    api.responder("POST", f"/runs/{ID}/importar/modelo", {"status_r": "FINISHED", "mensaje": "Tópicos cargados"})
    at = _preparar(_en_el_cluster(cola(ESPERANDO)))
    at.button(key=f"importar_modelo_{ID}").click().run()
    assert at.session_state["aviso_cola"] == ("success", f"Tarea #{ID}: Tópicos cargados")
    assert f"Tarea #{ID}: Tópicos cargados" in [s.value for s in at.success]


def test_el_error_al_importar_se_muestra_sin_perder_el_lugar(cola, api, archivo_subido):
    _cobertura(api)
    api.responder("POST", f"/runs/{ID}/importar", {"detail": "CSV inválido"}, 400)
    at = _preparar(_en_el_cluster(cola(ESPERANDO)))
    at.button(key=f"importar_csv_{ID}").click().run()
    assert "Error 400: CSV inválido" in [e.value for e in at.error]
    assert f"csv_importado_{ID}" not in at.session_state


def test_sin_archivo_no_se_puede_importar(cola, api):
    _cobertura(api)
    assert _preparar(_en_el_cluster(cola(ESPERANDO))).button(key=f"importar_csv_{ID}").disabled


def test_el_zip_se_bloquea_hasta_importar_el_csv(cola, api, archivo_subido):
    # El `.zip` cierra la tarea: si fuera primero, quedaría con tópicos y sin textos.
    _cobertura(api)
    at = _preparar(_en_el_cluster(cola(ESPERANDO)))
    assert at.button(key=f"importar_modelo_{ID}").disabled
    assert "Primero importá el CSV procesado." in [c.value for c in at.caption]


def test_traer_un_modelo_entrenado_en_el_cluster(cola, api, archivo_subido, monkeypatch):
    monkeypatch.setenv("CLUSTER_USUARIO", "ana")
    terminado = _run("FINISHED", "modelo", {"cluster": True}, is_training_r=True)
    api.responder("POST", f"/runs/{ID}/importar/modelo-entrenado", {"status_r": "FINISHED", "mensaje": "Modelo traído"})
    api.responder("GET", f"/runs/{ID}/cobertura", {"total": 100, "faltan": 0, "completo": True})
    at = cola(terminado)
    at.toggle(key="cola_ocultar_terminadas").set_value(False).run()
    assert any(f"run_{ID}_modelo_entrenado.zip" in c.value and "ana@" in c.value for c in at.code)
    at.button(key=f"importar_entrenado_{ID}").click().run()
    assert ("POST", f"/runs/{ID}/importar/modelo-entrenado", None) in api.escrituras


@pytest.mark.parametrize("faltan, texto", [
    (0, "no falta nada."),
    (30, "Faltan 30 de 100 mensajes preprocesados."),
])
def test_revisar_el_preprocesamiento_de_una_tarea_cerrada(cola, api, faltan, texto):
    _cobertura(api, faltan=faltan)
    at = cola(_run("FINISHED", "modelo", {"cluster": True}))
    at.toggle(key="cola_ocultar_terminadas").set_value(False).run()
    at.button(key=f"rescate_{ID}").click().run()
    assert texto in textos(at)


def test_si_revisar_falla_se_muestra_el_error(cola, api):
    api.responder("GET", f"/runs/{ID}/cobertura", {"detail": "se rompió"}, 500)
    at = cola(_run("FINISHED", "modelo", {"cluster": True}))
    at.toggle(key="cola_ocultar_terminadas").set_value(False).run()
    at.button(key=f"rescate_{ID}").click().run()
    assert "Error 500: se rompió" in [e.value for e in at.error]
