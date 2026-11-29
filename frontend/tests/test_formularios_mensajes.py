"""La página Mensajes: el muestreo, la descarga completa, crear una tarea con los
filtros elegidos, y las pestañas de estadísticas e idioma. El conteo y la muestra
se simulan; los catálogos, y las estadísticas cuando no hace falta otro caso, son
los reales.
"""

import json
from datetime import date

import pytest

from conftest import abrir_bloque, boton, leer, textos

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


def test_la_descarga_espera_cinco_minutos_y_llega_en_streaming(pagina, api, monkeypatch):
    import requests

    pedidos, get = [], requests.get

    def espiar(url, **kwargs):
        if url.endswith(EXPORTAR):
            pedidos.append({k: kwargs.get(k) for k in ("timeout", "stream")})
        return get(url, **kwargs)
    monkeypatch.setattr(requests, "get", espiar)
    api.responder("GET", MUESTREO, MUESTRA)
    api.responder("GET", EXPORTAR, "id_m,mensaje")
    _preparar_descarga(_muestrear(pagina()))
    assert pedidos == [{"timeout": 300, "stream": True}]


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


# ── Estadísticas ─────────────────────────────────────────────────────────────
# Las pestañas Estadísticas e Idioma arman lo pesado sólo abiertas (`.open`).

POR_ANIO = "/mensajes/estadisticas/por-anio"
POR_RED = "/mensajes/estadisticas/por-red-social"
POR_FORO = "/mensajes/estadisticas/por-foro"
POR_IDIOMA = "/mensajes/estadisticas/por-idioma"
DISTRIBUCION = "/mensajes/estadisticas/distribucion-probabilidad"


def _estadisticas(at):
    return abrir_bloque(at, "mensajes_tab", "Estadísticas")


def _idioma(at):
    return abrir_bloque(at, "mensajes_tab", "Idioma")


def _graficos(at):
    return [json.loads(g.proto.spec) for g in at.get("plotly_chart")]


def _donas(at):
    """Lo que dibuja cada dona: `(etiquetas, valores, textos, centro)`."""
    return [(f["data"][0]["labels"], f["data"][0]["values"], f["data"][0]["text"],
             f["layout"]["annotations"][0]["text"])
            for f in _graficos(at) if f["data"][0].get("type") == "pie"]


def _html(at):
    return "\n".join(str(m.value) for m in at.markdown)


def test_cerrada_la_pestania_no_cuenta_nada(pagina, api):
    # Lo simulado registra sus parámetros: si se pidiera, aparecería acá.
    api.responder("GET", POR_ANIO, [])
    api.responder("GET", POR_IDIOMA, [])
    pagina()
    assert POR_ANIO not in api.parametros and POR_IDIOMA not in api.parametros


def test_las_estadisticas_del_corpus_por_anio_y_por_red(pagina):
    por_anio = sorted(leer(POR_ANIO), key=lambda f: f["anio"])
    por_red = sorted(leer(POR_RED), key=lambda f: -f["cantidad"])
    at = _estadisticas(pagina())

    (anios, cantidades, textos_anio, centro), (redes, *_) = _donas(at)
    assert anios == [str(f["anio"]) for f in por_anio] and cantidades == [f["cantidad"] for f in por_anio]
    assert redes == [f["red_social"] for f in por_red]
    total = sum(cantidades)
    assert centro == f"<b>{total / 1e6:.1f} M</b><br>mensajes".replace(".", ",")
    # Una porción de menos del 4 % no lleva etiqueta: no entra. Su número está en la lista.
    chicos = [t for t, c in zip(textos_anio, cantidades) if c / total < 0.04]
    assert chicos and all(t == "" for t in chicos)
    html = _html(at)
    for f in por_anio:
        assert f'<span class="rt-cant">{f["cantidad"]:,}</span>'.replace(",", ".") in html
    assert "Ver mensajes por año como barras (más legible con muchos años)" in [e.label for e in at.expander]


@pytest.mark.parametrize("parte, total, texto", [
    (240, 1_000_000, "0,02 %"),       # más decimales cuanto más chico: no es "0,0 %"
    (5, 1_000_000, "0,001 %"),
    (25, 100, "25,0 %"),
])
def test_los_porcentajes_chicos_no_se_redondean_a_cero(pagina, api, parte, total, texto):
    api.responder("GET", POR_RED, [{"red_social": "Grande", "cantidad": total - parte},
                                   {"red_social": "Chica", "cantidad": parte}])
    html = _html(_estadisticas(pagina()))
    assert f'<span class="rt-pct">{texto}</span>' in html
    assert 'title="Chica"' in html


def test_con_una_red_elegida_reparte_por_foro(pagina, api):
    red = leer("/social-media")[0]
    api.responder("GET", POR_FORO, [{"foro": "r/uy", "cantidad": 30}, {"foro": "r/mvd", "cantidad": 10}])
    at = _estadisticas(pagina())
    at.selectbox(key="filtro_red_stats").set_value(red["name_sm"]).run()
    assert f"**Mensajes por foro — {red['name_sm']}**" in textos(at)
    assert api.parametros[POR_FORO] == {"id_sm": red["id_sm"]}
    assert _donas(at)[1][0] == ["r/uy", "r/mvd"]       # del más grande al más chico


def test_las_fechas_llegan_a_cada_estadistica(pagina, api):
    for ruta in (POR_ANIO, POR_RED):
        api.responder("GET", ruta, [])
    at = _estadisticas(pagina())
    at.date_input(key="rango_fechas_stats").set_value((date(2019, 3, 1), date(2019, 3, 31))).run()
    fechas = {"fecha_inicio": "2019-03-01", "fecha_fin": "2019-03-31"}
    assert api.parametros[POR_ANIO] == fechas and api.parametros[POR_RED] == fechas
    avisos = [i.value for i in at.info]
    assert "No hay datos para graficar." in avisos and "No hay datos para graficar con este filtro." in avisos


def test_las_fechas_al_reves_avisan_y_no_filtran(pagina, api):
    api.responder("GET", POR_ANIO, [{"anio": 2019, "cantidad": 1}])
    at = _estadisticas(pagina())
    at.date_input(key="rango_fechas_stats").set_value((date(2019, 5, 1), date(2019, 1, 1))).run()
    assert "La fecha de inicio no puede ser posterior a la fecha de fin." in [e.value for e in at.error]
    assert api.parametros[POR_ANIO] is None            # sin fechas: todo el histórico


def test_un_error_de_la_api_se_muestra_y_no_queda_en_cache(pagina, api):
    api.responder("GET", POR_ANIO, {"detail": "se rompió"}, 500)
    at = _estadisticas(pagina())
    assert "Error 500: se rompió" in [e.value for e in at.error]
    # La caché guarda sólo lo que salió bien: cuando la API vuelve, se ve sin esperar.
    api.responder("GET", POR_ANIO, [{"anio": 2019, "cantidad": 7}])
    at.run()
    assert "Error 500: se rompió" not in [e.value for e in at.error]
    assert _donas(at)[0][1] == [7]


# ── Idioma ───────────────────────────────────────────────────────────────────

def test_el_idioma_del_corpus(pagina):
    por_idioma = leer(POR_IDIOMA)
    at = _idioma(pagina())
    metricas = {m.label: m.value for m in at.metric}
    total = sum(f["cantidad"] for f in por_idioma)
    assert metricas["Mensajes con idioma"] == f"{total:,}".replace(",", ".")
    assert metricas["Idiomas distintos"] == str(len(por_idioma))
    assert metricas["Más frecuente"] == por_idioma[0]["idioma"]
    assert ":gray-badge[sin filtros de Estadísticas: todo el corpus]" in textos(at)
    tabla = next(d.value for d in at.dataframe if "probabilidad_promedio" in d.value)
    assert round(tabla["porcentaje"].sum()) == 100


def test_el_idioma_hereda_la_red_y_las_fechas_de_estadisticas(pagina, api):
    red = leer("/social-media")[0]
    for ruta in (POR_ANIO, POR_RED, POR_FORO, POR_IDIOMA):
        api.responder("GET", ruta, [])
    api.responder("GET", DISTRIBUCION, {"total": 0, "tramos": []})
    at = _estadisticas(pagina())
    at.selectbox(key="filtro_red_stats").set_value(red["name_sm"])
    at.date_input(key="rango_fechas_stats").set_value((date(2019, 3, 1), date(2019, 3, 31))).run()
    at = _idioma(at)

    pantalla = textos(at)
    assert f":blue-badge[:material/lan: red social: {red['name_sm']}]" in pantalla
    assert ":blue-badge[:material/calendar_month: fechas: 01/03/2019 a 31/03/2019]" in pantalla
    esperado = {"id_sm": red["id_sm"], "fecha_inicio": "2019-03-01", "fecha_fin": "2019-03-31"}
    assert api.parametros[POR_IDIOMA] == esperado and api.parametros[DISTRIBUCION] == esperado
    assert any(i.value.startswith("No hay mensajes con idioma detectado para este filtro. Si") for i in at.info)


def test_filtrar_por_confianza_lo_avisa_y_lo_manda(pagina, api):
    api.responder("GET", POR_IDIOMA, [{"idioma": "es", "cantidad": 3, "probabilidad_promedio": None}])
    api.responder("GET", DISTRIBUCION, {"total": 0, "tramos": []})
    at = _idioma(pagina())
    at.multiselect(key="idiomas_stats").set_value(["es"])
    at.slider(key="prob_stats").set_value((0.5, 1.0)).run()
    assert any("Filtrando por confianza entre 0.50 y 1.00" in i.value for i in at.info)
    assert api.parametros[POR_IDIOMA] == {"idiomas": ["es"], "prob_min": 0.5, "prob_max": 1.0}
    # Sin probabilidad guardada, la confianza queda vacía y no en 0.
    tabla = next(d.value for d in at.dataframe if "probabilidad_promedio" in d.value)
    assert tabla["probabilidad_promedio"].isna().all()


def test_la_distribucion_deja_afuera_del_grafico_lo_que_no_tiene_confianza(pagina, api):
    api.responder("GET", DISTRIBUCION, {"total": 10, "tramos": [
        {"tramo": 9, "etiqueta": "0.90 – 1.00 (incl.)", "cantidad": 6, "porcentaje": 60.0, "acumulado_desde": 6},
        {"tramo": 0, "etiqueta": "0.00 – 0.10", "cantidad": 3, "porcentaje": 30.0, "acumulado_desde": 9},
        {"tramo": -1, "etiqueta": "sin confianza guardada", "cantidad": 1, "porcentaje": 10.0,
         "acumulado_desde": None},
    ]})
    at = _idioma(pagina())
    tabla = next(d.value for d in at.dataframe if "acumulado_desde" in d.value)
    assert tabla["etiqueta"].tolist()[-1] == "sin confianza guardada"     # en la tabla sí
    assert _graficos(at)[-1]["data"][0]["x"] == ["0.00 – 0.10", "0.90 – 1.00 (incl.)"]   # en el eje, no
    assert any(c.value.startswith("Total con idioma detectado: 10.") for c in at.caption)


@pytest.mark.parametrize("ruta", [POR_IDIOMA, DISTRIBUCION])
def test_si_una_estadistica_de_idioma_falla_se_muestra(pagina, api, ruta):
    api.responder("GET", ruta, {"detail": "se rompió"}, 500)
    assert "Error 500: se rompió" in [e.value for e in _idioma(pagina()).error]
