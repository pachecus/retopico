"""La página Pipelines: ver, comparar, crear y editar pipelines y módulos. Se
simula el catálogo: cada caso necesita pasos, conteos o errores puntuales.
"""

from datetime import date

import pytest

from conftest import boton, leer, textos

pytestmark = pytest.mark.api

PAGINA = "pages/Pipelines.py"
ID_PP = 300
LISTA = [{"id_pp": ID_PP, "name_pp": "limpieza", "desc_pp": "Limpia", "steps_count": 2}]
PASOS = [{"id_p": 1, "name_p": "uno", "version_p": "1.0", "order_ps": 1, "params_p": {"a": 1}},
         {"id_p": 2, "name_p": "dos", "version_p": "2.0", "order_ps": 2, "params_p": None}]
DETALLE = {"id_pp": ID_PP, "name_pp": "limpieza", "desc_pp": "Limpia", "pasos": PASOS}
MODULOS = [{"id_p": i, "name_p": n, "version_p": v, "desc_p": "Hace algo", "date_p": "2026-01-01", "pipelines_count": c}
           for i, n, v, c in [(1, "uno", "1.0", 1), (2, "dos", "2.0", 0), (3, "tres", "1.0", 0)]]
MODULO = {**MODULOS[0], "params_p": {"archivo": "es.txt", "lista": [1, 2]}}

ETIQUETA_UNO = "uno (v1.0) · id 1"
ETIQUETA_DOS = "dos (v2.0) · id 2"


@pytest.fixture
def pagina(abrir, api):
    def armar(lista=LISTA, detalle=DETALLE, modulos=MODULOS, conteo=1500):
        for ruta, cuerpo in {"/preprocessing/pipelines": lista, f"/preprocessing/pipelines/{ID_PP}": detalle,
                             "/preprocessing/modules": modulos, "/preprocessing/modules/1": MODULO,
                             "/preprocessing/sandbox/conteo": {"cantidad": conteo}}.items():
            api.respuestas.setdefault(("GET", ruta), (200, cuerpo))
        return abrir(PAGINA)
    return armar


def _falla(api, metodo, ruta, detalle="se rompió", status=500):
    api.responder(metodo, ruta, {"detail": detalle}, status)
    return f"Error {status}: {detalle}"


def _errores(at):
    return [e.value for e in at.error]


def _campos(at, etiqueta):
    """Las etiquetas se repiten entre pestañas: en el orden de la página."""
    return [t for t in [*at.text_input, *at.text_area] if t.label == etiqueta]


def _botones(at, etiqueta):
    return [b for b in at.button if b.label == etiqueta]


# ── Ver ──────────────────────────────────────────────────────────────────────

def test_el_diagrama_muestra_los_pasos_en_orden(pagina):
    at = pagina()
    pantalla = textos(at)
    assert "**limpieza**" in pantalla and "Limpia" in [c.value for c in at.caption]
    # Una tarjeta por paso (`ui.flujo`), en el orden del pipeline.
    assert pantalla.index(":orange-badge[1] **uno**  \n:gray[v1.0]") < pantalla.index(":orange-badge[2] **dos**")
    assert [e.label for e in at.expander][:2] == ["Paso 1 · uno (v1.0)", "Paso 2 · dos (v2.0)"]
    assert "Este módulo no tiene parámetros registrados." in pantalla


def test_pipeline_sin_pasos(pagina):
    assert any("todavía no tiene pasos" in i.value for i in pagina(detalle={**DETALLE, "pasos": []}).info)


def test_el_catalogo_real_de_pipelines_se_dibuja(abrir, api):
    # Sin simular nada: que lo que devuelve la API de verdad entre en la pantalla.
    at = abrir(PAGINA)
    assert not at.exception
    assert any(p["name_pp"] in textos(at) for p in leer("/preprocessing/pipelines"))


def test_sin_pipelines_lo_dice_en_cada_pestania(pagina):
    pantalla = textos(pagina(lista=[]))
    for aviso in ("Todavía no hay pipelines registrados. Creá uno", "Todavía no hay pipelines registrados.",
                  "Todavía no hay pipelines para editar."):
        assert aviso in pantalla


@pytest.mark.parametrize("ruta", ["/preprocessing/pipelines", f"/preprocessing/pipelines/{ID_PP}"])
def test_si_el_catalogo_falla_se_muestra_el_error(pagina, api, ruta):
    error = _falla(api, "GET", ruta)
    assert error in _errores(pagina())


# ── Sandbox ──────────────────────────────────────────────────────────────────

MUESTRA = [{"id_m": 9, "red_social": "Reddit", "foro": "r/uruguay", "thread": "Hilo", "fecha": "2019-01-01",
            "fecha_procesado": "2026-01-01", "mensaje_original": "<b>Hola</b>", "mensaje_limpio": "hola"},
           {"id_m": 10, "red_social": "Reddit", "foro": "r/uruguay", "thread": "Hilo", "fecha": "2019-01-02",
            "fecha_procesado": "2026-01-01", "mensaje_original": "x", "mensaje_limpio": None}]
RUTA_MUESTREO = "/preprocessing/sandbox/muestreo"


def _muestrear(at):
    return boton(at, "Muestrear y comparar").click().run()


def test_el_conteo_habilita_el_muestreo(pagina):
    at = pagina()
    assert ":orange-badge[:material/forum: 1.500 mensajes procesados] :gray[disponibles con ese filtro]" in textos(at)
    assert not boton(at, "Muestrear y comparar").disabled


def test_sin_mensajes_procesados_no_se_puede_muestrear(pagina):
    at = pagina(conteo=0)
    assert any("todavía no tiene mensajes procesados" in i.value for i in at.info)
    assert boton(at, "Muestrear y comparar").disabled


def test_si_el_conteo_falla_avisa_y_no_deja_muestrear(pagina, api):
    _falla(api, "GET", "/preprocessing/sandbox/conteo")
    at = pagina()
    assert any("No se pudo calcular cuántos mensajes" in w.value for w in at.warning)
    assert boton(at, "Muestrear y comparar").disabled


def test_el_muestreo_manda_los_filtros_y_compara(pagina, api):
    api.responder("GET", RUTA_MUESTREO, MUESTRA)
    at = pagina()
    at.date_input(key="sandbox_desde").set_value(date(2019, 1, 1))
    at.date_input(key="sandbox_hasta").set_value(date(2019, 2, 1))
    at.selectbox(key="sandbox_red_social").set_value(next(r["name_sm"] for r in leer("/social-media")))
    _muestrear(at)

    params = api.parametros[RUTA_MUESTREO]
    assert (params["id_pp"], params["fecha_inicio"], params["fecha_fin"]) == (ID_PP, "2019-01-01", "2019-02-01")
    assert params["id_sm"] == next(r["id_sm"] for r in leer("/social-media"))
    assert params["cantidad"] == 5

    pantalla = textos(at)
    assert ":orange[:material/compare_arrows:] Comparación · limpieza" in pantalla
    # Lo que escribió la gente va con `st.text`: no se interpreta como HTML ni Markdown.
    assert [t.value for t in at.text] == ["<b>Hola</b>", "hola", "x"]
    assert "Sin texto limpio registrado." in [c.value for c in at.caption]
    assert ":orange-badge[Después] :gray-badge[1 → 0 palabras]" in pantalla
    assert ":orange-badge[2] **dos**  \n:gray[v2.0]" in pantalla


def test_las_fechas_al_reves_no_dejan_muestrear(pagina, api):
    at = pagina()
    at.date_input(key="sandbox_desde").set_value(date(2019, 2, 1))
    at.date_input(key="sandbox_hasta").set_value(date(2019, 1, 1)).run()
    assert "La fecha de inicio no puede ser posterior a la fecha de fin." in _errores(at)
    assert "Muestrear y comparar" not in [b.label for b in at.button]


def test_sin_filtros_opcionales_no_se_mandan(pagina, api):
    api.responder("GET", RUTA_MUESTREO, MUESTRA)
    _muestrear(pagina())
    assert api.parametros[RUTA_MUESTREO] == {"id_pp": ID_PP, "cantidad": 5}


def test_la_comparacion_sigue_a_la_vista_al_tocar_otra_cosa(pagina, api):
    api.responder("GET", RUTA_MUESTREO, MUESTRA)
    at = _muestrear(pagina())
    at.run()
    assert ":orange[:material/compare_arrows:] Comparación · limpieza" in textos(at)


def test_pipeline_sin_pasos_compara_igual(pagina, api):
    api.responder("GET", RUTA_MUESTREO, MUESTRA)
    at = _muestrear(pagina(detalle={**DETALLE, "pasos": []}))
    assert ":orange[:material/arrow_forward:]  \n:gray[0 pasos]" in textos(at)
    assert [t.value for t in at.text][0] == "<b>Hola</b>"


def test_el_muestreo_sin_resultados_lo_dice(pagina, api):
    api.responder("GET", RUTA_MUESTREO, [])
    assert any("No se encontraron mensajes procesados" in i.value for i in _muestrear(pagina()).info)


def test_si_el_muestreo_falla_se_muestra_el_error(pagina, api):
    error = _falla(api, "GET", RUTA_MUESTREO)
    assert error in _errores(_muestrear(pagina()))


def test_con_pocos_mensajes_la_cantidad_tiene_un_tope(pagina):
    slider = next(s for s in pagina(conteo=4).slider if s.label == "Cantidad a comparar")
    assert (slider.max, slider.value) == (4, 4)


def test_por_defecto_no_filtra_por_fecha(pagina):
    # Con el último año, el comparador arrancaba vacío si lo procesado era más viejo.
    at = pagina()
    assert (at.date_input(key="sandbox_desde").value, at.date_input(key="sandbox_hasta").value) == (None, None)


# ── Crear un pipeline ────────────────────────────────────────────────────────

def _llenar_y_crear(at, *modulos):
    _campos(at, "Nombre del pipeline *")[0].set_value("  nuevo  ")
    _campos(at, "Descripción")[0].set_value(" Para algo ")
    at.multiselect(key="crear_multiselect").set_value(list(modulos))
    return boton(at, "Crear pipeline").click().run()


def test_crear_con_secuencia_manda_los_dos_pedidos(pagina, api):
    api.responder("POST", "/preprocessing/pipelines", {"id_pp": 777}, 201)
    at = _llenar_y_crear(pagina(), ETIQUETA_DOS, ETIQUETA_UNO)
    assert api.de("POST", "/preprocessing/pipelines") == [{"name_pp": "nuevo", "desc_pp": "Para algo"}]
    assert api.de("PUT", "/preprocessing/pipelines/777/sequence") == [{"secuencia": [2, 1]}]
    assert any("(id 777)" in s.value for s in at.success)


def test_si_falla_la_secuencia_avisa_que_el_pipeline_ya_se_creo(pagina, api):
    api.responder("POST", "/preprocessing/pipelines", {"id_pp": 777}, 201)
    _falla(api, "PUT", "/preprocessing/pipelines/777/sequence")
    at = _llenar_y_crear(pagina(), ETIQUETA_UNO)
    assert any("se creó (id 777) pero falló" in w.value for w in at.warning)
    assert not at.success


def test_el_rechazo_al_crear_el_pipeline_se_muestra(pagina, api):
    error = _falla(api, "POST", "/preprocessing/pipelines", "Nombre repetido", 409)
    at = _llenar_y_crear(pagina(), ETIQUETA_UNO)
    assert error in _errores(at)
    assert api.de("PUT", "/preprocessing/pipelines/777/sequence") == []


def test_sin_elegir_modulos_lo_indica(pagina):
    assert any("Elegí al menos un módulo" in i.value for i in pagina().info)


def test_sin_modulos_en_el_catalogo_pide_crear_uno(pagina):
    assert any("Todavía no hay módulos en el catálogo." in w.value for w in pagina(modulos=[]).warning)


def test_si_los_modulos_no_cargan_se_muestra_el_error(pagina, api):
    error = _falla(api, "GET", "/preprocessing/modules")
    assert error in _errores(pagina())


# ── Editar un pipeline ───────────────────────────────────────────────────────

def _guardar_pipeline(at):
    return _botones(at, "Guardar cambios")[0].click().run()


def test_editar_arranca_con_lo_guardado_y_manda_los_dos_pedidos(pagina, api):
    at = pagina()
    assert _campos(at, "Nombre *")[0].value == "limpieza"
    assert at.multiselect(key=f"editar_{ID_PP}_multiselect").value == [ETIQUETA_UNO, ETIQUETA_DOS]
    _campos(at, "Nombre *")[0].set_value(" renombrado ")
    at.multiselect(key=f"editar_{ID_PP}_multiselect").set_value([ETIQUETA_DOS])
    _guardar_pipeline(at)
    assert api.de("PATCH", f"/preprocessing/pipelines/{ID_PP}") == [{"name_pp": "renombrado", "desc_pp": "Limpia"}]
    assert api.de("PUT", f"/preprocessing/pipelines/{ID_PP}/sequence") == [{"secuencia": [2]}]
    assert "Pipeline actualizado." in [s.value for s in at.success]


def test_editar_sin_nombre_no_se_manda(pagina, api):
    at = pagina()
    _campos(at, "Nombre *")[0].set_value("  ")
    _guardar_pipeline(at)
    assert "El nombre del pipeline es obligatorio." in _errores(at)
    assert api.escrituras == []


def test_si_falla_el_nombre_no_se_toca_la_secuencia(pagina, api):
    error = _falla(api, "PATCH", f"/preprocessing/pipelines/{ID_PP}", "Nombre repetido", 409)
    at = _guardar_pipeline(pagina())
    assert error in _errores(at)
    assert not at.success
    assert api.de("PUT", f"/preprocessing/pipelines/{ID_PP}/sequence") == []


def test_si_falla_la_secuencia_avisa_que_el_nombre_ya_se_guardo(pagina, api):
    error = _falla(api, "PUT", f"/preprocessing/pipelines/{ID_PP}/sequence", "No se puede", 409)
    at = _guardar_pipeline(pagina())
    assert f"Se guardaron el nombre y la descripción, pero no la secuencia: {error}" in _errores(at)
    assert not at.success


def test_borrar_un_pipeline_necesita_confirmar(pagina, api, orden_de_dibujo):
    at = pagina()
    assert at.button(key=f"btn_del_{ID_PP}").disabled
    at.checkbox(key=f"conf_del_{ID_PP}").check().run()
    at.button(key=f"btn_del_{ID_PP}").click().run()
    assert ("DELETE", f"/preprocessing/pipelines/{ID_PP}", None) in api.escrituras
    # Después del rerun: antes, no se llegaría a ver.
    assert orden_de_dibujo[-2:] == ["rerun", "success: Pipeline «limpieza» eliminado."]


def test_el_rechazo_al_borrar_un_pipeline_se_muestra(pagina, api):
    error = _falla(api, "DELETE", f"/preprocessing/pipelines/{ID_PP}", "Lo usa un run", 409)
    at = pagina()
    at.checkbox(key=f"conf_del_{ID_PP}").check().run()
    at.button(key=f"btn_del_{ID_PP}").click().run()
    assert error in _errores(at)


# ── Módulos ──────────────────────────────────────────────────────────────────

def test_ver_los_parametros_de_un_modulo_desde_la_tarjeta(pagina):
    at = pagina()
    at.button(key="btn_card_1").click().run()
    pantalla = textos(at)
    assert "### uno :orange-badge[v1.0]" in pantalla
    assert ":gray[archivo]  \n:orange[**es.txt**]" in pantalla
    assert ":gray[lista]  \n:orange[**list (2)**]" in pantalla    # lo anidado se resume en la ficha


def test_ver_los_parametros_desde_la_tabla(pagina):
    at = pagina()
    at.selectbox(key="select_modulo_tabla").set_value("uno (v1.0)")
    at.button(key="btn_params_tabla").click().run()
    assert ":gray[archivo]  \n:orange[**es.txt**]" in textos(at)


def test_modulo_sin_parametros_lo_dice(pagina, api):
    api.responder("GET", "/preprocessing/modules/1", {**MODULO, "params_p": None})
    at = pagina()
    at.button(key="btn_card_1").click().run()
    assert any("no tiene parámetros registrados" in i.value for i in at.info)


@pytest.mark.parametrize("clave", ["btn_card_1", "btn_params_tabla"])
def test_si_el_detalle_del_modulo_falla_se_muestra_el_error(pagina, api, clave):
    at = pagina()
    error = _falla(api, "GET", "/preprocessing/modules/1")
    at.button(key=clave).click().run()
    assert error in _errores(at)


def test_la_tabla_cuenta_los_modulos_en_uso(pagina):
    metricas = {m.label: m.value for m in pagina().metric}
    assert metricas["Módulos registrados"] == "3"
    assert metricas["Usados en al menos un pipeline"] == "1"


def test_sin_modulos_lo_dice_en_cada_pestania(pagina):
    pantalla = textos(pagina(modulos=[]))
    assert "Todavía no hay módulos para editar." in pantalla
    assert "Todavía no hay módulos en el catálogo. Creá uno" in pantalla


def _crear_modulo(at, nombre="stop", version="1.0", params=""):
    # "Nombre *": el de editar el pipeline, el de crear y el de editar el módulo.
    _campos(at, "Nombre *")[1].set_value(nombre)
    _campos(at, "Versión *")[0].set_value(version)
    _campos(at, "Parámetros (JSON, opcional)")[0].set_value(params)
    return boton(at, "Crear módulo").click().run()


def test_crear_un_modulo_interpreta_el_json(pagina, api):
    api.responder("POST", "/preprocessing/modules", {"id_p": 55}, 201)
    at = _crear_modulo(pagina(), " stop ", " 1.0 ", '{"archivo": "es.txt"}')
    assert api.de("POST", "/preprocessing/modules") == [
        {"name_p": "stop", "version_p": "1.0", "desc_p": None, "params_p": {"archivo": "es.txt"}}]
    assert any("(id 55)" in s.value for s in at.success)


@pytest.mark.parametrize("nombre, version", [("", "1.0"), ("stop", "  ")])
def test_crear_un_modulo_exige_nombre_y_version(pagina, api, nombre, version):
    at = _crear_modulo(pagina(), nombre, version)
    assert "Nombre y versión son obligatorios." in _errores(at)
    assert api.de("POST", "/preprocessing/modules") == []


def test_crear_un_modulo_con_json_invalido_no_se_manda(pagina, api):
    at = _crear_modulo(pagina(), params="{no es json")
    assert any("El JSON de parámetros no es válido" in e for e in _errores(at))
    assert api.de("POST", "/preprocessing/modules") == []


def test_el_rechazo_al_crear_un_modulo_se_muestra(pagina, api):
    error = _falla(api, "POST", "/preprocessing/modules", "Repetido", 409)
    assert error in _errores(_crear_modulo(pagina()))


def _guardar_modulo(at):
    return _botones(at, "Guardar cambios")[1].click().run()


def test_editar_un_modulo(pagina, api):
    at = pagina()
    assert _campos(at, "Nombre *")[2].value == "uno"
    assert '"archivo": "es.txt"' in _campos(at, "Parámetros (JSON)")[0].value
    _campos(at, "Nombre *")[2].set_value("renombrado")
    _campos(at, "Parámetros (JSON)")[0].set_value("")
    _guardar_modulo(at)
    assert api.de("PATCH", "/preprocessing/modules/1") == [
        {"name_p": "renombrado", "version_p": "1.0", "desc_p": "Hace algo", "params_p": None}]
    assert "Módulo actualizado." in [s.value for s in at.success]


def test_editar_un_modulo_valida_antes_de_mandar(pagina, api):
    at = pagina()
    _campos(at, "Versión *")[1].set_value("")
    _guardar_modulo(at)
    assert "Nombre y versión son obligatorios." in _errores(at)

    _campos(at, "Versión *")[1].set_value("1.0")
    _campos(at, "Parámetros (JSON)")[0].set_value("{no es json")
    _guardar_modulo(at)
    assert any("El JSON de parámetros no es válido" in e for e in _errores(at))
    assert api.de("PATCH", "/preprocessing/modules/1") == []


def test_el_rechazo_al_editar_un_modulo_se_muestra(pagina, api):
    error = _falla(api, "PATCH", "/preprocessing/modules/1", "No se puede", 409)
    assert error in _errores(_guardar_modulo(pagina()))


def test_si_el_detalle_para_editar_falla_se_muestra_el_error(pagina, api):
    error = _falla(api, "GET", "/preprocessing/modules/1")
    assert error in _errores(pagina())


def test_borrar_un_modulo_necesita_confirmar(pagina, api, orden_de_dibujo):
    at = pagina()
    assert at.button(key="btn_del_mod_1").disabled
    at.checkbox(key="conf_del_mod_1").check().run()
    at.button(key="btn_del_mod_1").click().run()
    assert ("DELETE", "/preprocessing/modules/1", None) in api.escrituras
    assert orden_de_dibujo[-2:] == ["rerun", "success: Módulo «uno (v1.0) · id 1» eliminado."]


def test_el_rechazo_al_borrar_un_modulo_se_muestra(pagina, api):
    error = _falla(api, "DELETE", "/preprocessing/modules/1", "Está en uso", 409)
    at = pagina()
    at.checkbox(key="conf_del_mod_1").check().run()
    at.button(key="btn_del_mod_1").click().run()
    assert error in _errores(at)
