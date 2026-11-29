"""Los formularios de la página Modelos: crear y editar instancias y modelos.

Los formularios se arman solos a partir del schema de cada modelo, así que se
prueban con un modelo simulado que tiene un parámetro de cada forma. Una sola
prueba recorre los modelos reales del catálogo. Nada de esto llega a la base.
"""

import copy

import pytest

from conftest import boton, boton_sin_clave, leer, textos

pytestmark = pytest.mark.api

PAGINA = "pages/Modelos.py"
ID_MODELO = 900
ID_INSTANCIA = 901

# Con las claves en el orden en que el formulario de edición las vuelve a armar:
# abrir este modelo y regenerar el JSON tiene que dar exactamente lo mismo.
SCHEMA = {
    "type": "object",
    "properties": {
        "temas": {"title": "Temas", "description": "Cuántos", "default": 10, "minimum": 2, "maximum": 50,
                  "type": ["integer"], "nullable": False},
        "alfa": {"title": "Alfa", "description": "", "default": 0.5, "minimum": 0.0, "maximum": 1.0,
                 "type": ["number", "null"], "nullable": True},
        "beta": {"title": "Beta", "description": "", "type": ["number", "null"], "nullable": True},
        "poda": {"title": "Poda", "description": "", "default": True, "type": ["boolean"], "nullable": False},
        "modo": {"title": "Modo", "enum": ["a", "b"], "description": "", "default": "b",
                 "type": ["string"], "nullable": False},
        "idioma": {"title": "Idioma", "description": "", "default": "es", "type": ["string"], "nullable": False},
        "nota": {"title": "Nota", "description": "", "type": ["string", "null"], "nullable": True},
    },
    "required": ["temas", "poda", "modo", "idioma"],
}
LOS_DEFAULTS = {"temas": 10, "alfa": 0.5, "beta": None, "poda": True, "modo": "b", "idioma": "es", "nota": None}
GUARDADOS = {"temas": 25, "alfa": 0.1, "beta": 0.3, "poda": False, "modo": "a", "idioma": "uy", "nota": "hola"}


def _modelo(**cambios):
    return {"id_mdl": ID_MODELO, "name_mdl": "Simulado", "desc_mdl": "Un modelo de prueba", "trainable_mdl": True,
            "params_mdl": copy.deepcopy(SCHEMA), **cambios}


def _instancia(**cambios):
    return {"id_mi": ID_INSTANCIA, "name_mi": "Guardada", **_modelo(), "has_training_run": False,
            "params_mi": dict(GUARDADOS), **cambios}


@pytest.fixture
def pagina(abrir, api):
    """La página con el catálogo simulado, o con el que se le pase."""
    def armar(modelos=None, instancias=None):
        api.responder("GET", "/models", [_modelo()] if modelos is None else modelos)
        api.responder("GET", "/model-instances", [_instancia()] if instancias is None else instancias)
        return abrir(PAGINA)
    return armar


def _elegir_modelo(at, id_mdl=ID_MODELO):
    return at.selectbox(key="inst_modelo_selector").set_value(id_mdl).run()


def _generar_instancia(at, nombre="Mi instancia"):
    at.text_input(key="inst_name").set_value(nombre)
    return at.button(key="inst_btn_gen").click().run()


# ── Crear una instancia ──────────────────────────────────────────────────────

def test_el_formulario_de_cada_modelo_real_se_dibuja_y_genera_el_json(abrir, api):
    # Es la prueba de que los schemas de verdad entran en el generador de formularios.
    modelos = leer("/models")
    assert modelos
    # El catálogo de prompts no se versiona: sin uno, el `prompt` del LLM quedaría
    # sin elegir y afuera del JSON, según lo que haya en la máquina.
    api.responder("GET", "/prompts", [{"id": "p1", "nombre": "Uno", "estrategia": "directa"}])
    at = abrir(PAGINA)
    for modelo in modelos:
        _elegir_modelo(at, modelo["id_mdl"])
        _generar_instancia(at, f"instancia de {modelo['name_mdl']}")
        assert not at.exception, (modelo["name_mdl"], [e.value for e in at.exception])
        assert at.session_state["inst_payload"]["id_mdl"] == modelo["id_mdl"]
        props = modelo["params_mdl"].get("properties", {})
        assert set(at.session_state["inst_payload"]["params_mi"]) == set(props)


def test_una_instancia_nueva_arranca_con_los_defaults_del_schema(pagina):
    at = _generar_instancia(_elegir_modelo(pagina()))
    assert at.session_state["inst_payload"] == {"id_mdl": ID_MODELO, "name_mi": "Mi instancia", "params_mi": LOS_DEFAULTS}
    assert any("Mi instancia" in s.value for s in at.success)


def test_los_valores_elegidos_llegan_a_lo_que_se_manda(pagina, api):
    at = _elegir_modelo(pagina())
    at.number_input(key="inst_p_temas").set_value(20)
    at.checkbox(key="inst_null_alfa").uncheck()
    at.number_input(key="inst_p_alfa").set_value(0.7)
    at.checkbox(key="inst_null_beta").uncheck()
    at.toggle(key="inst_p_poda").set_value(False)
    at.selectbox(key="inst_p_modo").set_value("a")
    at.text_input(key="inst_p_idioma").set_value("uy")
    at.checkbox(key="inst_null_nota").uncheck().run()
    at.text_input(key="inst_p_nota").set_value("una nota")
    _generar_instancia(at)
    at.button(key="inst_btn_save").click().run()

    # Sin mínimo ni default, `beta` arranca en 0 al sacarle el null.
    assert api.de("POST", "/model-instances") == [{
        "id_mdl": ID_MODELO, "name_mi": "Mi instancia",
        "params_mi": {"temas": 20, "alfa": 0.7, "beta": 0.0, "poda": False, "modo": "a", "idioma": "uy",
                      "nota": "una nota"},
    }]


def test_marcar_null_manda_null_aunque_haya_default(pagina):
    at = _elegir_modelo(pagina())
    at.checkbox(key="inst_null_alfa").check()
    _generar_instancia(at)
    assert at.session_state["inst_payload"]["params_mi"]["alfa"] is None


def test_instancia_sin_nombre_no_habilita_guardar(pagina):
    at = _generar_instancia(_elegir_modelo(pagina()), "   ")
    assert "El nombre de la instancia es obligatorio." in [e.value for e in at.error]
    assert at.button(key="inst_btn_save").disabled


def test_no_se_puede_guardar_antes_de_generar_el_json(pagina):
    assert _elegir_modelo(pagina()).button(key="inst_btn_save").disabled


def test_cambiar_algo_despues_de_generar_obliga_a_generar_de_nuevo(pagina):
    at = _generar_instancia(_elegir_modelo(pagina()))
    assert not at.button(key="inst_btn_save").disabled
    at.number_input(key="inst_p_temas").set_value(30).run()
    assert at.button(key="inst_btn_save").disabled


def test_guardar_una_instancia_limpia_el_formulario(pagina, api):
    at = _generar_instancia(_elegir_modelo(pagina()))
    at.button(key="inst_btn_save").click().run()
    assert len(api.de("POST", "/model-instances")) == 1
    assert "Instancia creada." in [s.value for s in at.success]
    assert any("entrenable" in i.value for i in at.info)   # el modelo se entrena, y eso se hace en Tareas
    assert at.selectbox(key="inst_modelo_selector").value == 0
    assert not at.session_state["inst_active"]


def test_el_error_al_guardar_la_instancia_se_muestra_y_no_borra_el_formulario(pagina, api):
    api.responder("POST", "/model-instances", {"detail": "Ya existe ese nombre"}, 409)
    at = _generar_instancia(_elegir_modelo(pagina()))
    at.button(key="inst_btn_save").click().run()
    assert any("Ya existe ese nombre" in e.value for e in at.error)
    assert at.text_input(key="inst_name").value == "Mi instancia"


def test_volver_al_selector_vacio_cierra_el_formulario(pagina):
    at = _elegir_modelo(pagina())
    at.selectbox(key="inst_modelo_selector").set_value(0).run()
    assert not at.session_state["inst_active"]
    assert "inst_btn_gen" not in [b.key for b in at.button]


def test_modelo_sin_hiperparametros(pagina):
    at = _generar_instancia(_elegir_modelo(pagina(modelos=[_modelo(params_mdl={})])))
    assert "Este modelo no requiere hiperparámetros." in [i.value for i in at.info]
    assert at.session_state["inst_payload"]["params_mi"] == {}


# ── El parámetro `prompt`, que se elige del catálogo ─────────────────────────

MODELO_LLM = _modelo(params_mdl={"properties": {"prompt": {
    "type": "string", "title": "Prompt", "x-catalogo": "prompts", "default": "p2"}}})
PROMPTS = [{"id": "p1", "nombre": "Uno", "estrategia": "directa"},
           {"id": "p2", "nombre": "Dos", "estrategia": "por_lotes"},
           {"id": "roto", "error": "YAML inválido"}]


def test_el_prompt_se_elige_del_catalogo_y_arranca_en_el_default(pagina, api):
    api.responder("GET", "/prompts", PROMPTS)
    api.responder("GET", "/prompt-variables", {"explicaciones": {"por_lotes": {"resumen": "De a lotes."}}})
    at = _elegir_modelo(pagina(modelos=[MODELO_LLM]))
    selector = at.selectbox(key="inst_p_prompt")
    assert selector.value == "p2"
    assert len(selector.options) == 2                   # el que no se pudo leer no se ofrece
    assert any("De a lotes." in c.value for c in at.caption)
    _generar_instancia(at)
    assert at.session_state["inst_payload"]["params_mi"] == {"prompt": "p2"}


def test_sin_prompts_en_el_catalogo_avisa_y_no_manda_el_parametro(pagina, api):
    api.responder("GET", "/prompts", [])
    at = _elegir_modelo(pagina(modelos=[MODELO_LLM]))
    assert any("no hay prompts en el catálogo" in w.value for w in at.warning)
    _generar_instancia(at)
    assert at.session_state["inst_payload"]["params_mi"] == {}


def test_si_el_catalogo_de_prompts_falla_se_muestra_el_error(pagina, api):
    api.responder("GET", "/prompts", {"detail": "se rompió"}, 500)
    at = _elegir_modelo(pagina(modelos=[MODELO_LLM]))
    assert any("no se pudo leer el catálogo de prompts" in e.value for e in at.error)


# ── Editar una instancia ─────────────────────────────────────────────────────

def _elegir_instancia(at):
    return at.selectbox(key="ie_selector_ui").set_value(ID_INSTANCIA).run()


def test_editar_arranca_con_los_valores_guardados(pagina):
    at = _elegir_instancia(pagina())
    assert at.text_input(key="ie_name").value == "Guardada"
    assert at.number_input(key="ie_p_temas").value == 25
    assert at.number_input(key="ie_p_alfa").value == 0.1
    assert at.toggle(key="ie_p_poda").value is False
    assert at.selectbox(key="ie_p_modo").value == "a"
    assert at.text_input(key="ie_p_nota").value == "hola"
    assert at.checkbox(key="ie_null_nota").value is False


def test_editar_respeta_un_null_guardado_aunque_haya_default(pagina):
    at = _elegir_instancia(pagina(instancias=[_instancia(params_mi={**GUARDADOS, "alfa": None})]))
    assert at.checkbox(key="ie_null_alfa").value is True
    at.button(key="ie_btn_gen").click().run()
    assert at.session_state["ie_payload"]["params_mi"]["alfa"] is None
    assert "No hay modificaciones en la instancia." in [i.value for i in at.info]


def test_editar_usa_el_default_si_el_parametro_no_esta_guardado(pagina):
    guardados = {k: v for k, v in GUARDADOS.items() if k != "alfa"}
    at = _elegir_instancia(pagina(instancias=[_instancia(params_mi=guardados)]))
    assert at.checkbox(key="ie_null_alfa").value is False
    assert at.number_input(key="ie_p_alfa").value == 0.5


def test_un_null_en_un_parametro_no_nulleable_usa_el_default(pagina):
    # `temas` no acepta null: ahí un null guardado es un faltante, no "automático".
    at = _elegir_instancia(pagina(instancias=[_instancia(params_mi={**GUARDADOS, "temas": None})]))
    assert at.number_input(key="ie_p_temas").value == 10


def test_editar_sin_cambios_lo_dice(pagina):
    at = _elegir_instancia(pagina())
    at.button(key="ie_btn_gen").click().run()
    assert "No hay modificaciones en la instancia." in [i.value for i in at.info]


def test_editar_muestra_la_diferencia_y_manda_lo_nuevo(pagina, api, orden_de_dibujo):
    at = _elegir_instancia(pagina())
    at.text_input(key="ie_name").set_value("Renombrada")
    at.number_input(key="ie_p_temas").set_value(30)
    at.checkbox(key="ie_null_nota").check()
    at.button(key="ie_btn_gen").click().run()
    diferencia = at.code[0].value
    assert '-  "name_mi": "Guardada"' in diferencia and '+  "name_mi": "Renombrada"' in diferencia

    at.button(key="ie_btn_save").click().run()
    assert api.de("PATCH", f"/model-instances/{ID_INSTANCIA}") == [
        {"name_mi": "Renombrada", "params_mi": {**GUARDADOS, "temas": 30, "nota": None}}]
    assert not at.session_state["ie_active"]            # guardado: el formulario se cierra
    assert orden_de_dibujo[-2:] == ["rerun", "toast: Instancia actualizada."]


def test_editar_sin_nombre_no_deja_guardar(pagina):
    at = _elegir_instancia(pagina())
    at.text_input(key="ie_name").set_value("  ")
    at.button(key="ie_btn_gen").click().run()
    assert "El nombre de la instancia es obligatorio." in [e.value for e in at.error]
    assert "ie_btn_save" not in [b.key for b in at.button]


def test_cambiar_despues_de_generar_esconde_el_guardado_de_la_instancia(pagina):
    at = _elegir_instancia(pagina())
    at.button(key="ie_btn_gen").click().run()
    at.text_input(key="ie_name").set_value("Otra").run()
    assert "ie_btn_save" not in [b.key for b in at.button]


def test_borrar_una_instancia(pagina, api, orden_de_dibujo):
    at = _elegir_instancia(pagina())
    at.button(key="ie_btn_del_confirm").click().run()
    assert ("DELETE", f"/model-instances/{ID_INSTANCIA}", None) in api.escrituras
    assert not at.session_state["ie_active"]
    assert orden_de_dibujo[-2:] == ["rerun", "toast: Instancia borrada."]


@pytest.mark.parametrize("boton_final, metodo, texto", [
    ("ie_btn_del_confirm", "DELETE", "Error al borrar: Error 409: La usa un run"),
    ("ie_btn_save", "PATCH", "Error al actualizar la instancia: Error 409: La usa un run"),
])
def test_el_rechazo_de_la_api_se_muestra_al_editar(pagina, api, boton_final, metodo, texto):
    api.responder(metodo, f"/model-instances/{ID_INSTANCIA}", {"detail": "La usa un run"}, 409)
    at = _elegir_instancia(pagina())
    at.button(key="ie_btn_gen").click().run()
    at.button(key=boton_final).click().run()
    assert texto in [e.value for e in at.error]
    assert at.session_state["ie_active"]                # sigue abierto, para corregir


# ── Listados y saltos a otras páginas ────────────────────────────────────────

def test_el_listado_muestra_los_parametros_y_marca_los_null(pagina):
    at = pagina(instancias=[_instancia(params_mi={"temas": 25, "alfa": None}),
                            _instancia(id_mi=902, params_mi=None)])
    pantalla = textos(at)
    # Una ficha por parámetro, con el título del schema; un null es el default del modelo.
    assert ":gray[Temas]  \n:violet[**25**]" in pantalla
    assert ":gray[Alfa]  \n:violet[**default**]" in pantalla
    assert "Esta instancia no tiene hiperparámetros configurados." in pantalla


@pytest.mark.parametrize("cambios, etiqueta", [
    ({}, "Generar run de entrenamiento"),
    ({"has_training_run": True}, "Generar run de ejecución"),   # ya entrenada
    ({"trainable_mdl": False}, "Generar run de ejecución"),     # pre-entrenado
])
def test_el_boton_de_run_depende_de_si_falta_entrenar(pagina, cambios, etiqueta):
    at = pagina(instancias=[_instancia(**cambios)])
    assert at.button(key=f"btn_run_{ID_INSTANCIA}").label == etiqueta


def test_generar_un_run_lleva_a_tareas_con_la_instancia_elegida(pagina):
    at = pagina()
    at.button(key=f"btn_run_{ID_INSTANCIA}").click().run()
    assert not at.exception
    assert any("Tareas" in t.value for t in at.title)
    assert at.selectbox(key="sb_id_mi_tareas").value == ID_INSTANCIA


def test_crear_instancia_desde_el_catalogo_deja_el_modelo_elegido(pagina):
    at = pagina()
    at.button(key=f"btn_cta_{ID_MODELO}").click().run()
    assert at.selectbox(key="inst_modelo_selector").value == ID_MODELO
    assert at.session_state["inst_active"]


def test_el_catalogo_muestra_los_limites_de_cada_parametro(pagina):
    at = pagina()
    tabla = next(d.value for d in at.dataframe if "Parámetro" in d.value)
    temas = tabla.set_index("Parámetro").loc["temas *"]
    assert (temas["Qué es"], temas["Default"], temas["Mín."], temas["Máx."]) == ("Temas", "10", "2", "50")
    assert tabla.set_index("Parámetro").loc["beta"]["Default"] == "—"
    assert "Hiperparámetros configurables (7)" in [e.label for e in at.expander]


def test_modelo_sin_parametros_en_el_catalogo(pagina):
    at = pagina(modelos=[_modelo(params_mdl={})])
    assert "Este modelo no requiere hiperparámetros configurables." in [i.value for i in at.info]


def test_sin_modelos_ni_instancias_lo_dice_en_cada_pestania(pagina):
    pantalla = textos(pagina(modelos=[], instancias=[]))
    for aviso in ("No hay instancias creadas.", "No hay modelos base registrados para instanciar.",
                  "No hay instancias registradas para editar.", "No hay modelos base registrados. Andá a",
                  "No hay modelos registrados para editar."):
        assert aviso in pantalla


# ── Crear un modelo ──────────────────────────────────────────────────────────

def _agregar_parametro(at, clave, titulo, tipo="Int", desc=""):
    """Agrega un parámetro y devuelve su id, que es el sufijo de sus campos."""
    boton_sin_clave(at, "Agregar parámetro").click().run()
    pid = at.session_state["mb_params"][-1]["id"]
    at.text_input(key=f"mb_p_key_{pid}").set_value(clave)
    at.text_input(key=f"mb_p_title_{pid}").set_value(titulo)
    at.text_input(key=f"mb_p_desc_{pid}").set_value(desc)
    at.selectbox(key=f"mb_p_type_{pid}").set_value(tipo).run()
    return pid


def _generar_modelo(at, nombre="Nuevo"):
    at.text_input(key="mb_name").set_value(nombre)
    return boton_sin_clave(at, "Generar JSON").click().run()


def test_modelo_sin_nombre_no_habilita_guardar(pagina):
    at = _generar_modelo(pagina(), "  ")
    assert "El nombre del modelo es obligatorio." in [e.value for e in at.error]
    assert boton_sin_clave(at, "Guardar modelo").disabled


@pytest.mark.parametrize("clave, titulo, error", [
    ("", "Título", "Existe un parametro sin identificador. Será ignorado."),
    ("alfa", "", "El parámetro 'alfa' no tiene título. Será ignorado."),
])
def test_parametro_incompleto_no_habilita_guardar(pagina, clave, titulo, error):
    at = pagina()
    _agregar_parametro(at, clave, titulo)
    _generar_modelo(at)
    assert error in [e.value for e in at.error]
    assert boton_sin_clave(at, "Guardar modelo").disabled


def test_el_schema_del_modelo_sale_de_lo_cargado_en_el_formulario(pagina, api):
    at = pagina()
    entero = _agregar_parametro(at, "temas", "Temas", "Int", " Cuántos ")
    at.checkbox(key=f"mb_p_hdef_{entero}").check()
    at.checkbox(key=f"mb_p_hmin_{entero}").check()
    at.checkbox(key=f"mb_p_hmax_{entero}").check().run()
    at.number_input(key=f"mb_p_def_{entero}").set_value(10)
    at.number_input(key=f"mb_p_min_{entero}").set_value(2)
    at.number_input(key=f"mb_p_max_{entero}").set_value(50).run()

    real = _agregar_parametro(at, "alfa", "Alfa", "Float")
    at.checkbox(key=f"mb_p_null_{real}").check()
    at.checkbox(key=f"mb_p_hdef_{real}").check()
    at.checkbox(key=f"mb_p_hmin_{real}").check()
    at.checkbox(key=f"mb_p_hmax_{real}").check().run()
    at.number_input(key=f"mb_p_def_{real}").set_value(0.5)
    at.number_input(key=f"mb_p_min_{real}").set_value(0.0)
    at.number_input(key=f"mb_p_max_{real}").set_value(1.0).run()

    bandera = _agregar_parametro(at, "poda", "Poda", "Bool")
    at.checkbox(key=f"mb_p_hdef_{bandera}").check().run()
    at.toggle(key=f"mb_p_def_bool_{bandera}").set_value(True).run()

    texto = _agregar_parametro(at, "idioma", "Idioma", "String")
    at.checkbox(key=f"mb_p_hdef_{texto}").check().run()
    at.text_input(key=f"mb_p_def_str_{texto}").set_value("es")

    at.text_area(key="mb_desc").set_value("La descripción")
    at.checkbox(key="mb_trainable").uncheck()
    _generar_modelo(at)
    boton_sin_clave(at, "Guardar modelo").click().run()

    assert api.de("POST", "/models") == [{
        "name_mdl": "Nuevo", "desc_mdl": "La descripción", "trainable_mdl": False,
        "params_mdl": {
            "type": "object",
            "properties": {
                "temas": {"title": "Temas", "description": "Cuántos", "default": 10, "minimum": 2, "maximum": 50,
                          "type": ["integer"], "nullable": False},
                "alfa": {"title": "Alfa", "description": "", "default": 0.5, "minimum": 0.0, "maximum": 1.0,
                         "type": ["number", "null"], "nullable": True},
                "poda": {"title": "Poda", "description": "", "default": True, "type": ["boolean"], "nullable": False},
                "idioma": {"title": "Idioma", "description": "", "default": "es", "type": ["string"],
                           "nullable": False},
            },
            # El que puede ser nulo no es obligatorio.
            "required": ["temas", "poda", "idioma"],
        },
    }]
    assert any("Modelo guardado" in s.value for s in at.success)
    assert at.session_state["mb_params"] == []          # el formulario quedó vacío
    assert at.text_input(key="mb_name").value == ""


def test_eliminar_un_parametro_lo_saca_del_schema(pagina):
    at = pagina()
    primero = _agregar_parametro(at, "uno", "Uno")
    _agregar_parametro(at, "dos", "Dos")
    at.button(key=f"mb_p_del_{primero}").click().run()
    _generar_modelo(at)
    assert list(at.session_state["mb_payload"]["params_mdl"]["properties"]) == ["dos"]


def test_cambiar_el_modelo_despues_de_generar_obliga_a_generar_de_nuevo(pagina):
    at = _generar_modelo(pagina())
    assert not boton_sin_clave(at, "Guardar modelo").disabled
    at.text_input(key="mb_name").set_value("Otro").run()
    assert boton_sin_clave(at, "Guardar modelo").disabled


def test_el_error_al_guardar_el_modelo_se_muestra(pagina, api):
    api.responder("POST", "/models", {"detail": "Nombre repetido"}, 409)
    at = _generar_modelo(pagina())
    boton_sin_clave(at, "Guardar modelo").click().run()
    assert "Error al guardar: Error 409: Nombre repetido" in [e.value for e in at.error]
    assert at.text_input(key="mb_name").value == "Nuevo"


# ── Editar un modelo ─────────────────────────────────────────────────────────

def _elegir_para_editar(at, modelo=ID_MODELO):
    return at.selectbox(key="me_selector_ui").set_value(modelo).run()


def _generar_edicion(at):
    return at.button(key="btn_me_gen_json").click().run()


def _pid(at, clave):
    return next(p["id"] for p in at.session_state["me_params"]
                if at.session_state[f"me_p_orig_{p['id']}"] == clave)


def _editado(at):
    return at.session_state["me_payload"]["params_mdl"]


def test_abrir_y_regenerar_un_modelo_no_cambia_nada(pagina):
    # El formulario reconstruye el schema desde sus campos, y no puede perder nada.
    at = _generar_edicion(_elegir_para_editar(pagina()))
    assert "No hay modificaciones en el modelo." in [i.value for i in at.info]
    assert _editado(at) == SCHEMA


def test_editar_conserva_el_enum_y_si_era_obligatorio_aunque_se_renombre(pagina):
    at = _elegir_para_editar(pagina())
    at.text_input(key=f"me_p_key_{_pid(at, 'modo')}").set_value("forma")
    _generar_edicion(at)
    schema = _editado(at)
    assert "modo" not in schema["properties"]
    assert schema["properties"]["forma"]["enum"] == ["a", "b"]
    assert "forma" in schema["required"]


def test_cambiar_el_tipo_descarta_el_enum(pagina):
    at = _elegir_para_editar(pagina())
    at.selectbox(key=f"me_p_type_{_pid(at, 'modo')}").set_value("Int").run()
    _generar_edicion(at)
    propiedad = _editado(at)["properties"]["modo"]
    assert "enum" not in propiedad and propiedad["type"] == ["integer"]


@pytest.mark.parametrize("nulo, obligatorio", [(False, True), (True, False)])
def test_un_parametro_agregado_al_editar_es_obligatorio_si_no_puede_ser_nulo(pagina, nulo, obligatorio):
    at = _elegir_para_editar(pagina())
    at.button(key="btn_me_add_param").click().run()
    pid = at.session_state["me_params"][-1]["id"]
    at.text_input(key=f"me_p_key_{pid}").set_value("nuevo")
    at.text_input(key=f"me_p_title_{pid}").set_value("Nuevo")
    at.checkbox(key=f"me_p_null_{pid}").set_value(nulo).run()
    _generar_edicion(at)
    assert ("nuevo" in _editado(at)["required"]) is obligatorio


def test_editar_cambia_los_defaults_y_los_limites(pagina):
    at = _elegir_para_editar(pagina())
    pid = _pid(at, "beta")
    at.checkbox(key=f"me_p_hdef_{pid}").check()
    at.checkbox(key=f"me_p_hmin_{pid}").check()
    at.checkbox(key=f"me_p_hmax_{pid}").check().run()
    at.number_input(key=f"me_p_def_{pid}").set_value(0.2)
    at.number_input(key=f"me_p_min_{pid}").set_value(0.1)
    at.number_input(key=f"me_p_max_{pid}").set_value(0.9)
    bandera = _pid(at, "poda")
    at.toggle(key=f"me_p_def_bool_{bandera}").set_value(False)
    idioma = _pid(at, "idioma")
    at.text_input(key=f"me_p_def_str_{idioma}").set_value("uy")
    _generar_edicion(at)
    propiedades = _editado(at)["properties"]
    assert (propiedades["beta"]["default"], propiedades["beta"]["minimum"], propiedades["beta"]["maximum"]) == (0.2, 0.1, 0.9)
    assert propiedades["poda"]["default"] is False
    assert propiedades["idioma"]["default"] == "uy"


def test_eliminar_un_parametro_al_editar(pagina):
    at = _elegir_para_editar(pagina())
    at.button(key=f"me_btn_del_{_pid(at, 'temas')}").click().run()
    _generar_edicion(at)
    assert "temas" not in _editado(at)["properties"] and "temas" not in _editado(at)["required"]


@pytest.mark.parametrize("campo, error", [
    ("key", "Existe un parametro sin identificador."),
    ("title", "El parámetro 'temas' no tiene título."),
])
def test_editar_con_un_parametro_incompleto_no_genera(pagina, campo, error):
    at = _elegir_para_editar(pagina())
    at.text_input(key=f"me_p_{campo}_{_pid(at, 'temas')}").set_value("")
    _generar_edicion(at)
    assert error in [e.value for e in at.error]
    assert not at.session_state["me_json_ready"]


def test_guardar_el_modelo_editado_manda_el_patch_y_cierra(pagina, api, orden_de_dibujo):
    at = _elegir_para_editar(pagina())
    at.text_input(key="me_name").set_value("Renombrado")
    _generar_edicion(at)
    assert '+  "name_mdl": "Renombrado"' in at.code[0].value
    boton(at, "Guardar cambios").click().run()
    enviado = api.de("PATCH", f"/models/{ID_MODELO}")
    assert len(enviado) == 1 and enviado[0]["name_mdl"] == "Renombrado"
    assert not at.session_state["me_active"]
    assert orden_de_dibujo[-2:] == ["rerun", "toast: Modelo actualizado."]


def test_borrar_un_modelo(pagina, api, orden_de_dibujo):
    at = _elegir_para_editar(pagina())
    boton_sin_clave(at, "Sí, Eliminar Definitivamente").click().run()
    assert ("DELETE", f"/models/{ID_MODELO}", None) in api.escrituras
    assert not at.session_state["me_active"]
    assert orden_de_dibujo[-2:] == ["rerun", "toast: Modelo eliminado."]


def test_el_rechazo_de_la_api_se_muestra_al_editar_un_modelo(pagina, api):
    api.responder("DELETE", f"/models/{ID_MODELO}", {"detail": "Lo usa una instancia"}, 409)
    api.responder("PATCH", f"/models/{ID_MODELO}", {"detail": "Schema inválido"}, 422)
    at = _elegir_para_editar(pagina())
    boton_sin_clave(at, "Sí, Eliminar Definitivamente").click().run()
    assert "No se pudo eliminar: Error 409: Lo usa una instancia" in [e.value for e in at.error]
    _generar_edicion(at)
    boton(at, "Guardar cambios").click().run()
    assert "Error al actualizar: Error 422: Schema inválido" in [e.value for e in at.error]
