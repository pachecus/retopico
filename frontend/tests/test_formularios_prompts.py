"""La página Prompts: el catálogo y el formulario, que se arma según la estrategia.
Se simula el catálogo: el real no se versiona y la prueba no depende de cuál haya.
"""

import pytest

from conftest import boton, textos

pytestmark = pytest.mark.api

PAGINA = "pages/Prompts.py"
FORMATO = {
    "estrategias": {"directa": {"descubrir": ["mensajes"], "asignar": []}, "por_lotes": {"lote": ["mensajes", "temas"]}},
    "fases": {"descubrir": {"nombre": "Descubrir", "que_hace": "Encuentra temas", "respuesta": '{"temas": []}'}},
    "explicaciones": {"directa": {"resumen": "En una pasada.", "pasos": ["Lee", "Responde"], "pedidos": "uno",
                                  "cuando": "siempre", "en_simple": "Pregunta de una"}},
}
PROMPT = {"id": "p1", "nombre": "Uno", "estrategia": "directa", "descripcion": "Desc", "creado": "2026-01-01T10:00:00",
          "ejemplos": {"descubrir": 1, "asignar": 0}, "instancias": [], "basado_en": None}
COMPLETO = {**PROMPT, "fases": {
    "descubrir": {"consigna": "Hola <b>\n{mensajes}", "ejemplos": [{"entrada": "ent", "respuesta": "{}"}]},
    "asignar": {"consigna": "Asigná", "ejemplos": []},
}}


@pytest.fixture
def pagina(abrir, api):
    def armar(*prompts):
        api.respuestas.setdefault(("GET", "/prompt-variables"), (200, FORMATO))
        api.respuestas.setdefault(("GET", "/prompts"), (200, list(prompts)))
        api.respuestas.setdefault(("GET", "/prompts/p1"), (200, COMPLETO))
        return abrir(PAGINA)
    return armar


def _exitos(at):
    return [s.value for s in at.success]


# ── El catálogo ──────────────────────────────────────────────────────────────

def test_el_catalogo_resume_cada_prompt(pagina):
    at = pagina({**PROMPT, "instancias": ["inst_a", "inst_b"]},
                {**PROMPT, "id": "p2", "nombre": "Dos", "basado_en": "p1"},
                {**PROMPT, "id": "p3", "nombre": "Tres", "basado_en": "borrado"})
    pantalla = textos(at)
    assert "**Uno** :violet-badge[directa] :gray[`p1`]" in pantalla
    assert ":gray-badge[:material/school: ejemplos por fase: 1 / 0]" in pantalla
    assert "creado el 2026-01-01 10:00" in pantalla
    assert ":blue-badge[:material/deployed_code: lo usan inst_a, inst_b]" in pantalla
    assert ":gray-badge[ninguna instancia lo usa]" in pantalla
    assert "basado en **Uno**" in pantalla              # por su nombre
    assert "basado en **borrado**" in pantalla          # si ya no está, el id que quedó


def test_un_prompt_en_uso_no_se_puede_borrar(pagina):
    at = pagina({**PROMPT, "instancias": ["inst_a"]})
    assert ":blue-badge[:material/deployed_code: lo usa inst_a]" in textos(at)
    assert at.get("popover")[0].proto.popover.disabled


def test_un_archivo_roto_avisa_y_no_tapa_los_demas(pagina):
    at = pagina({"id": "roto", "error": "YAML inválido"}, PROMPT)
    assert any("`roto.yaml` del catálogo no se puede usar: YAML inválido" in w.value for w in at.warning)
    assert "**Uno** :violet-badge[directa] :gray[`p1`]" in textos(at)
    # El roto no se ofrece como punto de partida.
    assert at.selectbox(key="pr_base").options == ["De cero (formulario vacío)", "A partir de: Uno"]


def test_catalogo_vacio_lo_dice(pagina):
    assert any("El catálogo está vacío." in i.value for i in pagina().info)


@pytest.mark.parametrize("ruta", ["/prompts", "/prompt-variables"])
def test_si_el_catalogo_no_carga_se_muestra_y_no_sigue(pagina, api, ruta):
    api.responder("GET", ruta, {"detail": "se rompió"}, 500)
    at = pagina()
    assert "No se pudo cargar el catálogo de prompts: Error 500: se rompió" in [e.value for e in at.error]
    assert not at.selectbox


def test_las_explicaciones_de_las_estrategias(pagina):
    at = pagina()
    pantalla = textos(at)
    # Una pestaña por estrategia, con lo que trae `explicaciones` de la API.
    assert [t.label for t in at.tabs][:2] == ["directa", "por_lotes"]
    assert "Pregunta de una" in [i.value for i in at.info]
    assert "En una pasada." in pantalla
    assert "1. Lee\n2. Responde" in pantalla
    assert "uno." in pantalla and "siempre" in pantalla
    assert "Esta estrategia no tiene explicación cargada en lib/prompts_llm." in [c.value for c in at.caption]


def test_ver_las_fases_de_un_prompt(pagina):
    at = pagina(PROMPT)
    at.toggle(key="pr_ver_p1").set_value(True).run()
    pantalla = textos(at)
    assert ":violet-badge[1. Descubrir]" in pantalla and ":violet-badge[2. asignar]" in pantalla
    # Las consignas como código: sin interpretar Markdown ni HTML, con sus saltos de línea.
    assert "Hola <b>\n{mensajes}" in [c.value for c in at.code]
    leyendas = [c.value for c in at.caption]
    assert "Ejemplo 1 · entrada" in leyendas and "Ejemplo 1 · respuesta" in leyendas
    assert "Sin ejemplos (zero-shot)." in leyendas


def test_si_el_detalle_del_prompt_falla_se_muestra_el_error(pagina, api):
    api.responder("GET", "/prompts/p1", {"detail": "No está"}, 404)
    at = pagina(PROMPT)
    at.toggle(key="pr_ver_p1").set_value(True).run()
    assert "Error 404: No está" in [e.value for e in at.error]


def test_borrar_un_prompt_avisa_al_volver(pagina, api):
    at = pagina(PROMPT)
    at.button(key="pr_borrar_p1").click().run()
    assert ("DELETE", "/prompts/p1", None) in api.escrituras
    assert "Prompt 'Uno' borrado." in _exitos(at)


def test_el_rechazo_al_borrar_un_prompt_se_muestra(pagina, api):
    api.responder("DELETE", "/prompts/p1", {"detail": "Lo usa una instancia"}, 409)
    at = pagina(PROMPT)
    at.button(key="pr_borrar_p1").click().run()
    assert "No se pudo borrar: Error 409: Lo usa una instancia" in [e.value for e in at.error]


# ── El formulario ────────────────────────────────────────────────────────────

def _estado(at, clave):
    return at.session_state[clave]


def test_el_formulario_sale_de_la_estrategia(pagina):
    at = pagina()
    pantalla = textos(at)
    assert "**Variables obligatorias** :orange-badge[:material/close: {mensajes}]" in pantalla
    assert 'Tiene que pedir esta respuesta (JSON): `{"temas": []}`' in pantalla
    assert "Pregunta de una" in [i.value for i in at.info]
    assert at.text_area(key="pr_descubrir_consigna").value == ""
    assert at.text_area(key="pr_asignar_consigna").value == ""


def test_las_variables_se_marcan_cuando_la_consigna_las_tiene(pagina):
    at = pagina()
    at.selectbox(key="pr_estrategia").set_value("por_lotes").run()
    at.text_area(key="pr_lote_consigna").set_value("Leé {mensajes}").run()
    assert ("**Variables obligatorias** :green-badge[:material/check: {mensajes}] "
            ":orange-badge[:material/close: {temas}]") in textos(at)


def test_usar_como_base_llena_el_formulario_menos_el_nombre(pagina):
    at = pagina({**PROMPT, "estrategia": "directa"})
    at.button(key="pr_base_p1").click().run()
    assert at.selectbox(key="pr_base").value == "p1"
    assert at.selectbox(key="pr_estrategia").value == "directa"
    assert at.text_input(key="pr_nombre").value == ""
    assert at.text_input(key="pr_descripcion").value == "Desc"
    assert at.text_area(key="pr_descubrir_consigna").value == "Hola <b>\n{mensajes}"
    assert at.text_area(key="pr_descubrir_ej0_entrada").value == "ent"
    assert "1 ejemplo(s): se le muestran al LLM después de la consigna." in [c.value for c in at.caption]


def test_elegir_el_punto_de_partida_y_volver_a_cero(pagina):
    at = pagina(PROMPT)
    at.selectbox(key="pr_base").set_value("p1").run()
    assert at.text_area(key="pr_asignar_consigna").value == "Asigná"
    at.selectbox(key="pr_base").set_value("").run()
    assert at.text_area(key="pr_asignar_consigna").value == ""
    assert at.text_input(key="pr_descripcion").value == ""


def test_si_no_se_puede_leer_la_base_avisa(pagina, api):
    api.responder("GET", "/prompts/p1", {"detail": "No está"}, 404)
    at = pagina(PROMPT)
    at.selectbox(key="pr_base").set_value("p1").run()
    assert "No se pudo leer el prompt: Error 404: No está" in [e.value for e in at.error]


def test_cambiar_la_estrategia_vacia_las_fases_y_suelta_la_base(pagina):
    at = pagina(PROMPT)
    at.selectbox(key="pr_base").set_value("p1").run()
    at.selectbox(key="pr_estrategia").set_value("por_lotes").run()
    assert at.selectbox(key="pr_base").value == ""
    assert at.text_area(key="pr_lote_consigna").value == ""
    assert "pr_descubrir_consigna" not in [t.key for t in at.text_area]
    assert ("**Variables obligatorias** :orange-badge[:material/close: {mensajes}] "
            ":orange-badge[:material/close: {temas}]") in textos(at)


def test_agregar_y_quitar_ejemplos_corre_los_de_abajo(pagina):
    at = pagina()
    for _ in range(3):
        at.button(key="pr_descubrir_agregar").click().run()
    for i, texto in enumerate(["a", "b", "c"]):
        at.text_area(key=f"pr_descubrir_ej{i}_entrada").set_value(texto)
        at.text_area(key=f"pr_descubrir_ej{i}_respuesta").set_value(texto.upper())
    at.run()

    at.button(key="pr_descubrir_quitar_0").click().run()
    assert _estado(at, "pr_descubrir_n") == 2
    assert at.text_area(key="pr_descubrir_ej0_entrada").value == "b"
    assert at.text_area(key="pr_descubrir_ej1_respuesta").value == "C"
    assert "pr_descubrir_ej2_entrada" not in [t.key for t in at.text_area]


def test_guardar_manda_todas_las_fases(pagina, api):
    api.responder("POST", "/prompts", {"id": "mi_prompt"}, 201)
    at = pagina(PROMPT)
    at.button(key="pr_base_p1").click().run()
    at.text_input(key="pr_nombre").set_value("Mi prompt")
    at.text_area(key="pr_descubrir_consigna").set_value("Nueva {mensajes}")
    at.button(key="pr_descubrir_agregar").click().run()     # queda vacío: se descarta
    at.button(key="pr_asignar_agregar").click().run()
    at.text_area(key="pr_asignar_ej0_entrada").set_value("a medias")  # va igual, para que la API avise
    boton(at, "Guardar prompt").click().run()

    assert api.de("POST", "/prompts") == [{
        "nombre": "Mi prompt", "estrategia": "directa", "descripcion": "Desc", "basado_en": "p1",
        "fases": {
            "descubrir": {"consigna": "Nueva {mensajes}", "ejemplos": [{"entrada": "ent", "respuesta": "{}"}]},
            "asignar": {"consigna": "Asigná", "ejemplos": [{"entrada": "a medias", "respuesta": ""}]},
        },
    }]
    assert "Prompt 'Mi prompt' creado (id `mi_prompt`)." in _exitos(at)
    # Quedó limpio para el siguiente.
    assert at.session_state["pr_nombre"] == "" and at.session_state["pr_base"] == ""


def test_el_rechazo_al_guardar_se_muestra_y_no_borra_lo_escrito(pagina, api):
    api.responder("POST", "/prompts", {"detail": "Falta {mensajes}"}, 422)
    at = pagina()
    at.text_input(key="pr_nombre").set_value("Mi prompt")
    boton(at, "Guardar prompt").click().run()
    assert "No se guardó: Error 422: Falta {mensajes}" in [e.value for e in at.error]
    assert at.text_input(key="pr_nombre").value == "Mi prompt"


# ── Importar ─────────────────────────────────────────────────────────────────

def test_sin_archivo_no_se_puede_importar(pagina):
    assert boton(pagina(), "Importar").disabled


def test_importar_un_yaml(pagina, api, archivo_subido):
    api.responder("POST", "/prompts/importar", {"mensaje": "Prompt importado"}, 201)
    at = pagina()
    boton(at, "Importar").click().run()
    assert ("POST", "/prompts/importar", None) in api.escrituras
    assert "Prompt importado." in _exitos(at)
    assert _estado(at, "pr_importados") == 1


def test_el_rechazo_al_importar_se_muestra(pagina, api, archivo_subido):
    api.responder("POST", "/prompts/importar", {"detail": "Nombre repetido"}, 409)
    at = pagina()
    boton(at, "Importar").click().run()
    assert "No se importó: Error 409: Nombre repetido" in [e.value for e in at.error]
    assert "pr_importados" not in at.session_state
