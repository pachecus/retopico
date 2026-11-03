"""La página Mensajes: el muestreo, la descarga completa y crear una tarea con los
filtros elegidos. El conteo y la muestra se simulan; los catálogos son los reales.
"""

from datetime import date

import pytest

from conftest import boton, leer, textos

pytestmark = pytest.mark.api

PAGINA = "pages/Mensajes.py"
CONTEO = "/mensajes/conteo"
MUESTREO = "/mensajes/muestreo"
EXPORTAR = "/mensajes/exportar"
MUESTRA = [{"id_m": 9, "red_social": "Reddit", "foro": "r/uy", "thread": "Hilo", "fecha": "2019-01-01",
            "idioma": "es", "probabilidad": 0.95, "mensaje": "<b>Hola</b>"},
           {"id_m": 10, "red_social": "Reddit", "foro": "r/uy", "thread": "Otro", "fecha": "2019-01-02",
            "idioma": None, "probabilidad": None, "mensaje": "chau"}]


@pytest.fixture
def pagina(abrir, api):
    def armar(cantidad=1500):
        api.respuestas.setdefault(("GET", CONTEO), (200, {"cantidad": cantidad}))
        return abrir(PAGINA)
    return armar


def _widget(at, tipo, etiqueta):
    return next(w for w in getattr(at, tipo) if w.label == etiqueta)


def _muestrear(at):
    return boton(at, "Muestrear").click().run()


def _con_todos_los_filtros(at):
    """Elige un valor en cada filtro y devuelve qué tiene que mandarse."""
    red = leer("/social-media")[0]
    snapshot = leer("/snapshots")[0]
    _widget(at, "date_input", "Rango de fechas").set_value((date(2019, 1, 1), date(2019, 2, 1)))
    _widget(at, "selectbox", "Red social").set_value(red["name_sm"])
    selector = _widget(at, "selectbox", "Snapshot")
    selector.set_value(next(o for o in selector.options if o.startswith(f"#{snapshot['id_ss']} ")))
    idiomas = at.multiselect(key="idiomas_muestreo")
    idioma = next(o for o in idiomas.options if o != "sin detectar")
    idiomas.set_value([idioma])
    at.slider(key="prob_muestreo").set_value((0.5, 1.0)).run()
    return {"fecha_inicio": "2019-01-01", "fecha_fin": "2019-02-01", "id_sm": red["id_sm"],
            "id_ss": snapshot["id_ss"], "idiomas": [idioma], "prob_min": 0.5, "prob_max": 1.0}


def _sin_tupla(params):
    return {k: list(v) if isinstance(v, tuple) else v for k, v in params.items()}


def test_el_conteo_y_el_muestreo_usan_los_mismos_filtros(pagina, api):
    api.responder("GET", MUESTREO, MUESTRA)
    at = pagina()
    esperado = _con_todos_los_filtros(at)
    assert _sin_tupla(api.parametros[CONTEO]) == esperado
    _muestrear(at)
    assert api.parametros[MUESTREO] == {**esperado, "cantidad": 30}


def test_la_muestra_se_muestra_y_sobrevive_a_otro_toque(pagina, api):
    api.responder("GET", MUESTREO, MUESTRA)
    at = _muestrear(pagina())
    metricas = {m.label: m.value for m in at.metric}
    assert metricas["Mensajes en la muestra"] == "2"
    assert metricas["Foros representados"] == "1"
    assert metricas["Threads representados"] == "2"
    assert metricas["Idiomas en la muestra"] == "1"   # los sin detectar no son un idioma más
    # El texto va tal cual, con `st.text`: ni Markdown ni HTML lo interpretan.
    assert [t.value for t in at.text] == ["<b>Hola</b>", "chau"]
    leyendas = [c.value for c in at.caption]
    assert "#9 · Reddit › r/uy › Hilo · 2019-01-01 · es · 0.95" in leyendas
    assert "#10 · Reddit › r/uy › Otro · 2019-01-02 · sin detectar" in leyendas
    at.run()
    assert "Mensajes en la muestra" in [m.label for m in at.metric]


def test_el_muestreo_sin_resultados_lo_dice(pagina, api):
    api.responder("GET", MUESTREO, [])
    assert any("No se encontraron mensajes" in i.value for i in _muestrear(pagina()).info)


def test_si_el_muestreo_falla_se_muestra_el_error(pagina, api):
    api.responder("GET", MUESTREO, {"detail": "se rompió"}, 500)
    assert "Error 500: se rompió" in [e.value for e in _muestrear(pagina()).error]


@pytest.mark.parametrize("cantidad, tope, valor", [(2, 2, 2), (4, 4, 4), (10, 10, 10), (5000, 300, 30)])
def test_la_cantidad_se_acomoda_a_lo_disponible(pagina, cantidad, tope, valor):
    slider = _widget(pagina(cantidad), "slider", "Cantidad a muestrear")
    assert (slider.max, slider.value) == (tope, valor)


def test_con_un_solo_mensaje_no_hay_slider_y_se_muestra_ese(pagina, api):
    api.responder("GET", MUESTREO, MUESTRA[:1])
    at = pagina(1)
    assert "Solo hay 1 mensaje disponible con este filtro: se va a mostrar ese." in [c.value for c in at.caption]
    assert not [s for s in at.slider if s.label == "Cantidad a muestrear"]
    _muestrear(at)
    assert api.parametros[MUESTREO]["cantidad"] == 1


def test_sin_mensajes_no_se_puede_muestrear(pagina):
    at = pagina(0)
    assert any("No hay mensajes que cumplan ese filtro" in i.value for i in at.info)
    assert boton(at, "Muestrear").disabled


def test_si_el_conteo_falla_avisa_y_deja_muestrear(pagina, api):
    api.responder("GET", CONTEO, {"detail": "se rompió"}, 500)
    at = pagina()
    assert any("No se pudo calcular cuántos mensajes" in w.value for w in at.warning)
    assert not boton(at, "Muestrear").disabled


def test_sin_rango_completo_no_filtra_por_fecha(pagina, api):
    at = pagina()
    _widget(at, "date_input", "Rango de fechas").set_value(()).run()
    assert "fecha_inicio" not in api.parametros[CONTEO]


# ── La descarga completa ─────────────────────────────────────────────────────

def _preparar_descarga(at):
    return boton(at, "Preparar descarga completa (CSV)").click().run()


def test_la_descarga_completa_respeta_todos_los_filtros(pagina, api):
    api.responder("GET", MUESTREO, MUESTRA)
    api.responder("GET", EXPORTAR, "id_m,mensaje")
    at = pagina()
    esperado = _con_todos_los_filtros(at)
    _muestrear(at)
    _preparar_descarga(at)
    assert _sin_tupla(api.parametros[EXPORTAR]) == esperado
    assert at.session_state["exportacion_csv"] == b"id_m,mensaje"


def test_si_la_descarga_falla_se_muestra_y_descarta_la_anterior(pagina, api):
    api.responder("GET", MUESTREO, MUESTRA)
    api.responder("GET", EXPORTAR, "id_m,mensaje")
    at = _preparar_descarga(_muestrear(pagina()))
    assert "exportacion_csv" in at.session_state

    api.responder("GET", EXPORTAR, {"detail": "se rompió"}, 500)
    _preparar_descarga(at)
    assert "Error 500: se rompió" in [e.value for e in at.error]
    assert "exportacion_csv" not in at.session_state


# ── Crear una tarea con estos filtros ────────────────────────────────────────

def test_crear_tarea_lleva_los_filtros_a_encolar(pagina):
    snapshot = leer("/snapshots")[0]
    at = pagina()
    _widget(at, "date_input", "Rango de fechas").set_value((date(2019, 1, 1), date(2019, 2, 1)))
    selector = _widget(at, "selectbox", "Snapshot")
    selector.set_value(next(o for o in selector.options if o.startswith(f"#{snapshot['id_ss']} ")))
    idiomas = at.multiselect(key="idiomas_muestreo")
    idioma = next(o for o in idiomas.options if o != "sin detectar")
    idiomas.set_value([idioma])
    at.slider(key="prob_muestreo").set_value((0.5, 1.0)).run()
    boton(at, "Crear tarea con estos filtros").click().run()

    assert not at.exception
    assert any("Tareas" in t.value for t in at.title)
    assert at.selectbox(key="nueva_tarea_id_ss").value == snapshot["id_ss"]
    assert at.date_input(key="nueva_tarea_fecha_inicio").value == date(2019, 1, 1)
    assert at.date_input(key="nueva_tarea_fecha_fin").value == date(2019, 2, 1)
    assert at.multiselect(key="nueva_tarea_idiomas").value == [idioma]
    assert at.slider(key="nueva_tarea_prob").value == (0.5, 1.0)


def test_con_una_red_elegida_no_se_puede_crear_la_tarea(pagina):
    # Un run no filtra por red: la tarea no vería el universo que se está mirando.
    at = pagina()
    _widget(at, "selectbox", "Red social").set_value(leer("/social-media")[0]["name_sm"]).run()
    assert boton(at, "Crear tarea con estos filtros").disabled
    assert any("elegí 'Todas' en red social" in c.value for c in at.caption)


# ── Sin catálogos ────────────────────────────────────────────────────────────

def test_sin_snapshots_ni_redes_lo_dice_y_sigue(pagina, api):
    api.responder("GET", "/snapshots", [])
    api.responder("GET", "/social-media", {"detail": "se rompió"}, 500)
    at = pagina()
    assert not at.exception
    leyendas = [c.value for c in at.caption]
    assert ":material/info: No hay snapshots registrados." in leyendas
    assert ":material/info: No se pudo cargar el catálogo de redes sociales." in leyendas


def test_si_el_resumen_falla_avisa(pagina, api):
    api.responder("GET", "/resumen", {"detail": "se rompió"}, 500)
    assert any("No se pudo cargar el resumen del corpus" in w.value for w in pagina().warning)
