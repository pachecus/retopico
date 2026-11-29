"""La página Grid search: armar una grilla y correrla en el cluster.

El modelo y las tareas se simulan; los catálogos del corpus (snapshots, pipelines,
idiomas, foros) son los de la API de prueba.
"""

import io
import tarfile
from datetime import date

import pytest
import streamlit as st

from components import grilla
from conftest import leer, textos

IMPORTAR_ZIPS = "Zips sueltos"  # la opción de pages/Grilla.py, que no se puede importar

pytestmark = pytest.mark.api

PAGINA = "pages/Grilla.py"
ID_MDL = 900
MODELO = {"id_mdl": ID_MDL, "name_mdl": "Simulado", "trainable_mdl": True, "params_mdl": {"properties": {
    "temas": {"type": "integer", "title": "Temas", "default": 10, "description": "Cuántos"},
    "modo": {"type": "string", "enum": ["a", "b"], "default": "b"},
    "poda": {"type": "boolean", "default": True},
    "idioma": {"type": "string", "default": "es"},
}}}


@pytest.fixture
def pagina(abrir, api):
    def armar(*runs, modelos=(MODELO,)):
        api.respuestas.setdefault(("GET", "/runs"), (200, list(runs)))
        api.respuestas.setdefault(("GET", "/models"), (200, list(modelos)))
        api.respuestas.setdefault(("POST", "/model-instances"), (201, {"id_mi": 801}))
        api.respuestas.setdefault(("POST", "/runs"), (201, {"id_r": 901}))
        return abrir(PAGINA)
    return armar


def _p(campo, modelo=ID_MDL):
    return f"gr_p_{modelo}_{campo}"


def _rojos(at):
    return [c.value for c in at.caption if c.value.startswith(":red[")]


def _crear(at):
    return at.button(key="gr_crear").click().run()


def _armada(at, nombre="prueba", temas="10, 20"):
    at.text_input(key="gr_nombre").set_value(nombre)
    at.text_input(key=_p("temas")).set_value(temas)
    return at.run()


# ── Armar la grilla ──────────────────────────────────────────────────────────

def test_los_campos_arrancan_en_los_defaults_del_schema(pagina):
    at = pagina()
    assert at.text_input(key=_p("temas")).value == "10"
    assert at.multiselect(key=_p("modo")).value == ["b"]
    assert at.multiselect(key=_p("poda")).value == [True]
    assert at.text_input(key=_p("idioma")).value == '"es"'


def test_sin_nombre_no_se_puede_crear(pagina):
    at = pagina()
    assert "Poné un nombre a la grilla para poder crearla." in [c.value for c in at.caption]
    assert at.button(key="gr_crear").disabled


def test_la_tabla_muestra_cada_combinacion(pagina):
    at = _armada(pagina())
    assert at.button(key="gr_crear").label == "Crear 2 instancia(s) y mandarlas al cluster"
    tabla = at.dataframe[0].value
    assert tabla["Instancia y tarea"].tolist() == ["prueba · temas=10", "prueba · temas=20"]
    assert "2 valores" in [c.value for c in at.caption]


def test_un_solo_valor_es_una_sola_instancia(pagina):
    at = _armada(pagina(), temas="10")
    assert "Ningún hiperparámetro tiene más de un valor: es una sola instancia." in [c.value for c in at.caption]
    assert at.dataframe[0].value["Instancia y tarea"].tolist() == ["prueba"]


def test_crear_manda_una_instancia_y_una_tarea_por_combinacion(pagina, api):
    id_ss = leer("/snapshots")[0]["id_ss"]
    at = _armada(pagina())
    at.selectbox(key="gr_id_ss").set_value(id_ss)
    at.date_input(key="gr_fecha_inicio").set_value(date(2019, 1, 1))
    at.date_input(key="gr_fecha_fin").set_value(date(2019, 2, 1))
    at.slider(key="gr_prob").set_value((0.5, 1.0)).run()
    id_pp = at.selectbox(key="gr_id_pp").value
    _crear(at)

    base = {"modo": "b", "poda": True, "idioma": "es"}
    assert api.de("POST", "/model-instances") == [
        {"id_mdl": ID_MDL, "name_mi": "prueba · temas=10", "params_mi": {"temas": 10, **base}},
        {"id_mdl": ID_MDL, "name_mi": "prueba · temas=20", "params_mi": {"temas": 20, **base}},
    ]
    tareas = api.de("POST", "/runs")
    assert [t["desc_r"] for t in tareas] == ["prueba · temas=10", "prueba · temas=20"]
    assert tareas[0] == {
        "id_pp": id_pp, "id_ss": id_ss, "id_mi": 801, "desc_r": "prueba · temas=10",
        "params_r": {grilla.CLAVE_GRILLA: "prueba", "prob_min": 0.5, "prob_max": 1.0,
                     "fecha_inicio": "2019-01-01", "fecha_fin": "2019-02-01"},
        "is_training_r": True, "for_cluster": True,
    }
    assert any("2 instancia(s) y tarea(s) creadas" in s.value for s in at.success)
    assert at.session_state["gr_nombre"] == ""          # quedó libre para la siguiente


def test_crear_para_correr_en_la_pc(pagina, api):
    at = _armada(pagina())
    at.toggle(key="gr_for_cluster").set_value(False).run()
    assert at.button(key="gr_crear").label == "Crear 2 instancia(s) y encolarlas en la PC"
    _crear(at)
    assert {t["for_cluster"] for t in api.de("POST", "/runs")} == {False}
    assert any("encoladas" in s.value for s in at.success)


def test_los_idiomas_y_las_fuentes_van_en_las_tareas(pagina, api):
    at = _armada(pagina())
    idioma = next(o for o in at.multiselect(key="gr_idiomas").options if o != "sin detectar")
    at.multiselect(key="gr_idiomas").set_value([idioma])
    next(c for c in at.checkbox if (c.key or "").startswith("gr_red_")).uncheck().run()
    _crear(at)
    params = api.de("POST", "/runs")[0]["params_r"]
    assert params["idiomas"] == [idioma]
    assert params["foros"] and not set(params["foros"]) & at.session_state["gr_foros_excluidos"]


# ── Lo que impide crearla ────────────────────────────────────────────────────

@pytest.mark.parametrize("nombre, temas, problema", [
    ("prueba", "diez", "`temas`:"),
    ("x" * 120, "10, 20", "Los nombres de las instancias llegan a"),
    ("prueba", ",".join(str(n) for n in range(1, grilla.MAX_COMBINACIONES + 2)), "combinaciones y el máximo es"),
])
def test_valores_invalidos_no_dejan_crear(pagina, nombre, temas, problema):
    at = _armada(pagina(), nombre, temas)
    assert any(problema in c for c in _rojos(at)), _rojos(at)
    assert at.button(key="gr_crear").disabled


def test_tiene_que_elegirse_al_menos_un_valor_de_una_lista(pagina):
    at = _armada(pagina())
    at.multiselect(key=_p("modo")).set_value([]).run()
    assert any("Elegí al menos uno." in c for c in _rojos(at))
    assert at.button(key="gr_crear").disabled


def test_el_nombre_no_puede_repetir_una_grilla(pagina):
    at = _armada(pagina(_tarea(), modelos=[MODELO]), "existente")
    assert any("Ya hay una grilla que se llama **existente**" in c for c in _rojos(at))


def test_las_fechas_al_reves_no_dejan_crear(pagina):
    at = _armada(pagina())
    at.date_input(key="gr_fecha_inicio").set_value(date(2019, 5, 1))
    at.date_input(key="gr_fecha_fin").set_value(date(2019, 1, 1)).run()
    assert any("'Desde' no puede ser posterior a 'Hasta'." in c for c in _rojos(at))


def test_sin_fuentes_no_se_puede_crear(pagina):
    at = _armada(pagina())
    for casilla in [c for c in at.checkbox if (c.key or "").startswith("gr_red_")]:
        casilla.uncheck()
    at.run()
    assert any("Incluí al menos un foro" in c for c in _rojos(at))


def test_sin_pipelines_no_se_puede_crear(pagina, api):
    api.responder("GET", "/preprocessing/pipelines", [])
    assert any("No hay ningún pipeline" in c for c in _rojos(_armada(pagina())))


@pytest.mark.parametrize("ruta, texto", [
    ("/snapshots", "No se pudieron cargar los snapshots"),
    ("/preprocessing/pipelines", "No se pudieron cargar los pipelines"),
])
def test_si_un_catalogo_no_carga_lo_dice_y_no_deja_crear(pagina, api, ruta, texto):
    api.responder("GET", ruta, {"detail": "se rompió"}, 500)
    at = _armada(pagina())
    assert any(texto in e.value for e in at.error)
    assert at.button(key="gr_crear").disabled


def test_si_las_tareas_no_cargan_no_deja_crear(pagina, api):
    api.responder("GET", "/runs", {"detail": "se rompió"}, 500)
    at = _armada(pagina())
    assert any("No se pudieron leer las tareas existentes" in c for c in _rojos(at))
    assert "Error 500: se rompió" in [e.value for e in at.error]


def test_si_los_modelos_no_cargan_no_dibuja_el_formulario(pagina, api):
    api.responder("GET", "/models", {"detail": "se rompió"}, 500)
    at = pagina()
    assert any("No se pudieron cargar los modelos" in e.value for e in at.error)
    assert "gr_crear" not in [b.key for b in at.button]


def test_sin_modelos_entrenables_lo_dice(pagina):
    at = pagina(modelos=[{**MODELO, "trainable_mdl": False}])
    assert any("No hay modelos entrenables cargados." in i.value for i in at.info)


def test_si_el_conteo_falla_avisa(pagina, api):
    api.responder("GET", "/mensajes/conteo?", {"detail": "se rompió"}, 500)
    assert any("No se pudo calcular el conteo" in w.value for w in pagina().warning)


# ── Si algo falla a mitad de camino ──────────────────────────────────────────

def test_si_falla_una_instancia_dice_cuantas_quedaron_sin_crear(pagina, api):
    api.responder("POST", "/model-instances", {"detail": "Repetida"}, 409)
    at = _crear(_armada(pagina()))
    texto = next(e.value for e in at.error if "No se pudo crear la instancia" in e.value)
    assert "**prueba · temas=10**" in texto and "Quedaron sin crear 1 combinación(es) más." in texto
    assert len(api.de("POST", "/model-instances")) == 1  # se corta ahí


def test_si_falla_una_tarea_avisa_que_la_instancia_ya_quedo(pagina, api):
    api.responder("POST", "/runs", {"detail": "Pipeline inválido"}, 400)
    at = _crear(_armada(pagina(), temas="10"))
    assert any("(id 801) se creó pero su tarea no" in e.value for e in at.error)


# ── Ver las grillas ──────────────────────────────────────────────────────────

def _tarea(id_r=501, estado="INTERRUPTED", nombre="existente", cluster=True, **extra):
    params = {grilla.CLAVE_GRILLA: nombre}
    if cluster:
        params["cluster"] = True
    return {"id_r": id_r, "status_r": estado, "params_r": params, "id_mi": 800 + id_r % 100,
            "instancia": f"inst {id_r}", "modelo": "Simulado", "topic_qtty_r": None, **extra}


class _Archivo:
    """Lo que devuelve `st.file_uploader` por cada archivo."""

    def __init__(self, name, contenido=b"contenido"):
        self.name = name
        self._contenido = contenido

    def getvalue(self):
        return self._contenido


@pytest.fixture
def archivos_subidos(monkeypatch):
    """`archivos_subidos("run_501_modelo.zip", ...)`: lo que devuelve el selector múltiple
    de los zips sueltos."""
    def elegir(*nombres):
        monkeypatch.setattr(st, "file_uploader", lambda *a, **k: [_Archivo(n) for n in nombres])
    return elegir


@pytest.fixture
def tar_subido(monkeypatch):
    """`tar_subido({"run_501_modelo.zip": b"...", ...})`: el TAR de resultados, armado en
    memoria. Con `crudo`, esos bytes tal cual (un archivo que no es un TAR)."""
    def elegir(miembros=None, crudo=None):
        if crudo is None:
            buffer = io.BytesIO()
            with tarfile.open(fileobj=buffer, mode="w") as tf:
                for nombre, contenido in miembros.items():
                    info = tarfile.TarInfo(nombre)
                    info.size = len(contenido)
                    tf.addfile(info, io.BytesIO(contenido))
            crudo = buffer.getvalue()
        monkeypatch.setattr(st, "file_uploader", lambda *a, **k: _Archivo("grilla_existente.tar", crudo))
    return elegir


def _importar(at, modo=None):
    """Elige qué se sube (el TAR viene elegido) y aprieta Importar."""
    if modo:
        at.radio(key="gr_modo_importar").set_value(modo).run()
    return at.button(key="gr_importar").click().run()


def test_sin_grillas_lo_dice(pagina):
    assert any("Todavía no hay grillas." in i.value for i in pagina().info)


def test_las_tareas_sueltas_no_son_grillas(pagina):
    assert any("Todavía no hay grillas." in i.value for i in pagina({"id_r": 1, "params_r": {}, "status_r": "READY"}).info)


def test_la_grilla_resume_sus_tareas(pagina, api):
    api.responder("GET", "/evaluations", [
        {"id_r": 502, "name_em": "topic_diversity", "status_ev": "FINISHED", "global": {"topics": 12}},
        {"id_r": 501, "name_em": "npmi", "status_ev": "FINISHED", "global": {"topics": 99}},
    ])
    at = pagina(_tarea(501), _tarea(502, "FINISHED"))
    metricas = {m.label: m.value for m in at.metric}
    assert (metricas["Tareas"], metricas["Esperando el resultado"], metricas["Terminadas"]) == ("2", "1", "1")
    tabla = next(d.value for d in at.dataframe if "Tarea" in d.value)
    assert tabla["Tarea"].tolist() == ["#501", "#502"]
    assert tabla["Tópicos"].tolist()[1] == 12


@pytest.mark.parametrize("tareas, tipo, texto", [
    ([_tarea(cluster=False, estado="READY")], "info", "**1** tarea(s) en ejecución"),
    ([_tarea(cluster=False, estado="FINISHED")], "success", "Todas las tareas locales de esta grilla finalizaron."),
    ([_tarea(501, "FINISHED", cluster=False), _tarea(502, "ERROR", cluster=False)], "warning", "Terminaron 1 de 2"),
    ([_tarea(estado="FINISHED")], "success", "Ninguna tarea de esta grilla espera un resultado del cluster."),
])
def test_lo_que_dice_si_no_hay_nada_que_esperar_del_cluster(pagina, tareas, tipo, texto):
    assert any(texto in e.value for e in getattr(pagina(*tareas), tipo))


# ── Borrar la grilla ─────────────────────────────────────────────────────────

def test_borrar_saca_solo_lo_que_no_tiene_resultado(pagina, api):
    at = pagina(_tarea(501), _tarea(502, "FINISHED"), _tarea(503, "ERROR"))
    assert any("Las demás (1) se quedan." in e.value for e in at.error)
    at.button(key="gr_borrar").click().run()
    assert [(m, r) for m, r, _ in api.escrituras] == [
        ("DELETE", "/runs/501"), ("DELETE", "/model-instances/801"),
        ("DELETE", "/runs/503"), ("DELETE", "/model-instances/803"),
    ]
    assert at.session_state["gr_sel"] == "existente"
    assert any("se borraron 2 tarea(s) con sus instancias" in s.value for s in at.success)


def test_borrar_informa_lo_que_no_se_pudo(pagina, api):
    api.responder("DELETE", "/runs/501", {"detail": "Tiene tópicos"}, 409)
    api.responder("DELETE", "/model-instances/802", {"detail": "La usa otra"}, 409)
    at = pagina(_tarea(501), _tarea(502))
    at.button(key="gr_borrar").click().run()
    errores = [e.value for e in at.error]
    assert "Tarea #501: Error 409: Tiene tópicos" in errores
    assert "Instancia 802 (de la tarea #502): Error 409: La usa otra" in errores
    assert any("se borraron 1 tarea(s)" in s.value for s in at.success)


# ── Correr la grilla en el cluster ───────────────────────────────────────────

def _preparar(at):
    return at.button(key="gr_preparar").click().run()


def _cobertura(api, total=100, faltan=0):
    api.responder("GET", "/runs/501/cobertura", {"total": total, "faltan": faltan, "completo": faltan == 0})


def test_preparar_junta_las_configuraciones_en_un_tar(pagina, api, monkeypatch):
    monkeypatch.setenv("CLUSTER_USUARIO", "ana")
    _cobertura(api)
    api.responder("GET", "/runs/501/exportar/yaml", "a: 1")
    api.responder("GET", "/runs/502/exportar/yaml", "a: 2")
    at = _preparar(pagina(_tarea(501), _tarea(502)))

    assert not at.exception
    lote = at.session_state["gr_lote_existente"]
    assert lote["estado"] == "ok" and lote["ids"] == [501, 502]
    with tarfile.open(fileobj=io.BytesIO(lote["tar"])) as tar:
        assert tar.getnames() == ["run_501_config.yaml", "run_502_config.yaml"]
        assert tar.extractfile("run_502_config.yaml").read() == b"a: 2"
    assert any("los 100 textos ya preprocesados" in c.value for c in at.caption)
    assert any("ana@" in c.value for c in at.code)


def test_sin_usuario_avisa(pagina, monkeypatch):
    monkeypatch.delenv("CLUSTER_USUARIO", raising=False)
    at = pagina(_tarea())
    assert any("Falta tu usuario del cluster" in w.value for w in at.warning)
    assert any("<tu_usuario>@" in c.value for c in at.code)


def test_con_el_corpus_sin_preprocesar_no_arma_el_lote(pagina, api):
    _cobertura(api, total=1000, faltan=250)
    at = _preparar(pagina(_tarea()))
    assert any("Faltan preprocesar 250 de 1.000" in w.value for w in at.warning)
    assert "gr_importar" not in [b.key for b in at.button]


def test_si_la_cobertura_falla_se_muestra_el_error(pagina, api):
    api.responder("GET", "/runs/501/cobertura", {"detail": "se rompió"}, 500)
    assert "Error 500: se rompió" in [e.value for e in _preparar(pagina(_tarea())).error]


def test_si_un_yaml_falla_dice_de_que_tarea(pagina, api):
    _cobertura(api)
    api.responder("GET", "/runs/501/exportar/yaml", {"detail": "se rompió"}, 500)
    at = _preparar(pagina(_tarea()))
    assert any(e.value.startswith("Tarea #501: Error 500") for e in at.error)


def test_si_cambian_las_pendientes_hay_que_preparar_de_nuevo(pagina, api):
    _cobertura(api)
    api.responder("GET", "/runs/501/exportar/yaml", "a: 1")
    api.responder("GET", "/runs/502/exportar/yaml", "a: 2")
    at = _preparar(pagina(_tarea(501), _tarea(502)))
    api.responder("GET", "/runs", [_tarea(501), _tarea(502, "FINISHED")])
    at.run()
    assert "Las tareas pendientes cambiaron: prepará los archivos de nuevo." in [c.value for c in at.caption]


def test_sin_archivos_no_se_puede_importar(pagina):
    assert pagina(_tarea()).button(key="gr_importar").disabled


def test_importar_manda_cada_archivo_a_su_tarea_y_avisa_el_resto(pagina, api, archivos_subidos):
    api.responder("POST", "/runs/501/importar/modelo", {"mensaje": "Listo"})
    api.responder("POST", "/runs/502/importar/modelo", {"detail": "ZIP roto"}, 400)
    archivos_subidos("run_501_modelo.zip", "run_502_modelo.zip", "run_501_modelo (1).zip", "run_999_modelo.zip")
    at = _importar(pagina(_tarea(501), _tarea(502)), IMPORTAR_ZIPS)

    assert [r for m, r, _ in api.escrituras if m == "POST"] == ["/runs/501/importar/modelo", "/runs/502/importar/modelo"]
    assert "Tarea #501: Listo" in [s.value for s in at.success]
    errores = [e.value for e in at.error]
    assert "Tarea #502: Error 400: ZIP roto" in errores
    assert "`run_501_modelo (1).zip`: el nombre no es `run_<id>_modelo.zip`." in errores
    assert "`run_999_modelo.zip`: la tarea #999 no espera un resultado en esta grilla." in errores
    assert at.session_state["gr_tanda"] == 1            # vacía el selector


def test_los_resultados_del_import_se_ven_aunque_ya_no_quede_nada_pendiente(pagina, api, archivos_subidos):
    api.responder("POST", "/runs/501/importar/modelo", {"mensaje": "Listo"})
    api.despues_de("POST", "/runs/501/importar/modelo",
                   lambda: api.responder("GET", "/runs", [_tarea(501, "FINISHED")]))
    archivos_subidos("run_501_modelo.zip")
    at = _importar(pagina(_tarea(501)), IMPORTAR_ZIPS)
    pantalla = textos(at)
    assert "Tarea #501: Listo" in pantalla
    assert "Ninguna tarea de esta grilla espera un resultado del cluster." in pantalla


def test_importar_el_tar_manda_cada_zip_a_su_tarea(pagina, api, tar_subido):
    api.responder("POST", "/runs/501/importar/modelo", {"mensaje": "Listo"})
    api.responder("POST", "/runs/502/importar/modelo", {"mensaje": "Listo"})
    # Con carpeta adelante, como sale si el TAR se armó desde otra ruta.
    tar_subido({"run_501_modelo.zip": b"uno", "resultados/run_502_modelo.zip": b"dos",
                "notas.txt": b"x", "otra/run_501_modelo.zip": b"repetido"})
    at = _importar(pagina(_tarea(501), _tarea(502)))

    assert [r for m, r, _ in api.escrituras if m == "POST"] == ["/runs/501/importar/modelo", "/runs/502/importar/modelo"]
    assert ["Tarea #501: Listo", "Tarea #502: Listo"] == [s.value for s in at.success if s.value.startswith("Tarea")]
    errores = [e.value for e in at.error]
    assert "`notas.txt`: el nombre no es `run_<id>_modelo.zip`, se saltea." in errores
    assert any("`run_501_modelo.zip` está repetido en el TAR" in e for e in errores)
    assert at.session_state["gr_tanda"] == 1


def test_un_archivo_que_no_es_tar_no_importa_nada(pagina, api, tar_subido):
    tar_subido(crudo=b"esto no es un tar")
    at = _importar(pagina(_tarea(501)))
    assert [m for m, _, _ in api.escrituras] == []
    assert any("No se pudo leer el archivo como TAR" in e.value for e in at.error)
