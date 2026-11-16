"""
Página: Explorador de Mensajes.

Permite navegar el corpus de mensajes almacenados en la base de datos:
- Muestreo aleatorio filtrado por fecha, red social, snapshot, idioma(s) y
  confianza de la detección, para tener una visión general rápida del
  contenido — y para poder mirar a mano la zona dudosa del clasificador.
- Estadísticas del corpus (mensajes por año, mensajes por red social).
- Idioma detectado: distribución por idioma y reparto de la confianza en
  tramos, que es lo que se mira para decidir dónde poner el umbral.

Los datos se leen a través de la API REST (`/mensajes/*`, `/social-media`,
`/snapshots`).
"""

import os
import sys
from datetime import date, timedelta
from html import escape

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import requests
import streamlit as st

# Asegurar que components/ esté en el path cuando se corre desde pages/
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from components.language import (
    RANGO_PROB_COMPLETO,
    aviso_filtro_incompatible,
    cargar_idiomas,
    params_de_probabilidad,
)
from components.colores import chart_colors, chart_sequential, color_red, color_tema
from components.sidebar import render_sidebar
from components.tasks import prefill_task
from components.ui import con_miles, metric_row, numero

API_BASE = os.getenv("API_BASE_URL", "http://api:8404")

st.set_page_config(
    page_title="Mensajes · ReTópico",
    page_icon="static/retopico_icono.svg",
    layout="wide",
    initial_sidebar_state="expanded",
)

# Los gráficos toman la paleta del tema (.streamlit/config.toml); las redes
# sociales, su color fijo (components/colores.py), el mismo del Sankey de Tópicos.
# `separators`: punto de miles en ejes y tooltips, como numero() (components/ui.py).
# Todos los gráficos de esta página son cantidades de mensajes.
def _porcentaje(parte: float, total: float) -> str:
    """Con más decimales cuanto más chico: una red de 240 mensajes no es "0,0 %"."""
    pct = 100 * parte / total if total else 0
    digitos = 1 if pct >= 1 else 2 if pct >= .01 else 3
    return f"{pct:.{digitos}f} %".replace(".", ",")


def _compacto(n: int) -> str:
    """`14832748` → `14,8 M`; por debajo del millón, entero."""
    return f"{n / 1e6:.1f} M".replace(".", ",") if n >= 1_000_000 else numero(n)


# Las porciones con menos de esto no llevan etiqueta: no entra. Su número está
# en la lista de abajo.
ETIQUETA_MIN = .04


def dona(nombres: list[str], valores: list[int], colores: list[str]) -> go.Figure:
    """La forma del reparto, con el total en el medio. En el orden dado, desde
    las 12 y en el sentido del reloj; sin leyenda (la lista de abajo la hace)."""
    total = sum(valores)
    textos = [f"{n}<br>{_porcentaje(v, total)}" if total and v / total >= ETIQUETA_MIN else ""
              for n, v in zip(nombres, valores)]
    fig = go.Figure(go.Pie(
        labels=nombres, values=valores, hole=.58, sort=False, direction="clockwise",
        # Que la etiqueta gire con su porción y, si no entra, vaya afuera: derecha
        # adentro, Plotly la achicaba hasta que no se leía.
        marker=dict(colors=colores), text=textos, textinfo="text", textposition="auto",
        insidetextorientation="auto", textfont=dict(size=13),
        hovertemplate="<b>%{label}</b><br>%{value:,} mensajes · %{percent}<extra></extra>",
    ))
    fig.update_layout(**CHART_LAYOUT, height=300, showlegend=False, annotations=[dict(
        text=f"<b>{_compacto(total)}</b><br>mensajes", showarrow=False,
        font=dict(size=17, color=color_tema()["text"]))])
    return fig


# La lista va con su estilo: los colores, de las variables del tema (components/ui.py).
_LISTA_CSS = """<style>
.rt-lista { display: grid; grid-template-columns: minmax(0, 1.5fr) auto auto minmax(50px, 1fr);
            gap: .4rem .9rem; align-items: center; font-size: .85rem; margin-top: .2rem;
            max-height: 320px; overflow-y: auto; }
.rt-lista .rt-nombre { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.rt-lista .rt-nombre i { display: inline-block; width: .6rem; height: .6rem; border-radius: 50%;
                         margin-right: .45rem; vertical-align: middle; }
.rt-lista .rt-cant { text-align: right; font-variant-numeric: tabular-nums; }
.rt-lista .rt-pct { text-align: right; color: var(--rt-gris); font-variant-numeric: tabular-nums; }
.rt-lista .rt-barra { height: 6px; border-radius: 3px; overflow: hidden;
                      background: color-mix(in srgb, var(--rt-gris) 18%, transparent); }
.rt-lista .rt-barra b { display: block; height: 100%; border-radius: 3px; }
</style>"""


def lista(nombres: list[str], valores: list[int], colores: list[str]) -> str:
    """Cada parte con su color, su cantidad exacta, su porcentaje y una barrita
    contra la más grande. Las chicas, que en la dona son una astilla, se leen
    igual que las grandes; su barrita tiene un mínimo para que se vea."""
    total, mayor = sum(valores), max(valores, default=0) or 1
    filas = "".join(
        f'<span class="rt-nombre" title="{escape(str(n))}"><i style="background:{c}"></i>{escape(str(n))}</span>'
        f'<span class="rt-cant">{numero(v)}</span><span class="rt-pct">{_porcentaje(v, total)}</span>'
        f'<span class="rt-barra"><b style="width:{max(100 * v / mayor, 1.5):.1f}%;background:{c}"></b></span>'
        for n, v, c in zip(nombres, valores, colores)
    )
    return f'{_LISTA_CSS}<div class="rt-lista">{filas}</div>'


# Los gráficos decorativos (las tortas) van sin la barra de Plotly (zoom,
# descargar...); los de análisis la conservan. Mismo criterio que Snapshots.
SIN_BARRA = {"displayModeBar": False}
CHART_LAYOUT = dict(paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)",
                    margin=dict(t=10, b=10, l=10, r=10), separators=",.")

# ── Sidebar ───────────────────────────────────────────────────────────────────
render_sidebar()


# ── Helper ────────────────────────────────────────────────────────────────────
def fetch(endpoint: str, params: dict | None = None, timeout: int = 15):
    """GET a la API. Devuelve (data, error_msg)."""
    try:
        r = requests.get(f"{API_BASE}{endpoint}", params=params, timeout=timeout)
        r.raise_for_status()
        return r.json(), None
    except requests.exceptions.ConnectionError:
        return None, f"No se puede conectar a la API en `{API_BASE}`."
    except requests.exceptions.Timeout:
        return None, f"La API tardó más de {timeout}s en responder (timeout)."
    except requests.exceptions.HTTPError as e:
        try:
            detalle = e.response.json().get("detail", e.response.text)
        except Exception:
            detalle = e.response.text
        return None, f"Error {e.response.status_code}: {detalle}"
    except requests.exceptions.RequestException as e:
        return None, f"Error de red al consultar la API: {e}"


def cargar_redes_sociales():
    """Catálogo de redes sociales para los combobox de filtro."""
    data, err = fetch("/social-media")
    if err or not data:
        return []
    return data


@st.cache_data(ttl=60, show_spinner=False)
def cargar_snapshots():
    """Cortes del corpus disponibles, para muestrear sobre el mismo universo
    que va a ver un run."""
    data, err = fetch("/snapshots")
    if err or not data:
        return []
    return data


def descargar_csv_completo(params: dict, timeout: int = 300):
    """
    Pide a `/mensajes/exportar` el universo COMPLETO de mensajes que cumplen
    los filtros dados (sin el límite de la muestra) y devuelve los bytes del
    CSV listos para `st.download_button`.

    A diferencia de `fetch()`, acá no se espera JSON: la API devuelve
    `text/csv` en streaming, así que se lee el contenido crudo de la
    respuesta. El timeout es más generoso que el resto de la página porque el
    universo completo (sin tope de cantidad) puede ser mucho más grande que
    cualquier muestra.
    """
    try:
        r = requests.get(f"{API_BASE}/mensajes/exportar", params=params, timeout=timeout, stream=True)
        r.raise_for_status()
        return r.content, None
    except requests.exceptions.ConnectionError:
        return None, f"No se puede conectar a la API en `{API_BASE}`."
    except requests.exceptions.Timeout:
        return None, f"La API tardó más de {timeout}s en responder (timeout)."
    except requests.exceptions.HTTPError as e:
        try:
            detalle = e.response.json().get("detail", e.response.text)
        except Exception:
            detalle = e.response.text
        return None, f"Error {e.response.status_code}: {detalle}"
    except requests.exceptions.RequestException as e:
        return None, f"Error de red al consultar la API: {e}"


@st.cache_data(ttl=30, show_spinner=False)
def contar_mensajes_cacheado(params_tuple: tuple):
    """
    Wrapper cacheado sobre /mensajes/conteo.

    Sin esto, cada interacción del usuario en CUALQUIER parte de la página
    (Streamlit re-ejecuta todo el script en cada rerun) vuelve a disparar la
    misma consulta de conteo, aunque el filtro no haya cambiado. Con TTL de
    30s alcanza para que la barra de progreso/slider se sienta responsiva
    sin machacar la API. `params_tuple` tiene que ser hasheable (por eso no
    se pasa el dict directo, y por eso la lista de idiomas viaja como tupla:
    `requests` repite el parámetro igual que con una lista).
    """
    params = dict(params_tuple)
    # Timeout generoso: en un corpus grande, contar sobre fechas amplias sin
    # filtro de red social puede tardar bastante más que una consulta simple.
    return fetch("/mensajes/conteo", params=params, timeout=30)


# Las estadísticas recorren el corpus entero (millones de mensajes) y tardan de
# segundos a más de medio minuto. Sin caché se recalculaban en cada clic de la
# página aunque el filtro no cambiara; con caché, un filtro ya visto vuelve al
# instante. El tiempo de espera, amplio: con el corpus completo, 30 s no alcanzaban.
STATS_CACHE_SECS = 600
STATS_TIMEOUT = 180


class _ErrorDeAPI(Exception):
    """Para que un error de la API no quede guardado en la caché: la función
    cacheada lo larga en vez de devolverlo, y `fetch_estadisticas` lo atrapa."""


@st.cache_data(ttl=STATS_CACHE_SECS, show_spinner=False)
def _estadisticas_cacheadas(endpoint: str, params_items: tuple):
    # Las listas viajan como tuplas (la caché necesita algo hasheable) y vuelven
    # a lista para `requests`, que las repite (`?idiomas=es&idiomas=pt`).
    params = {k: list(v) if isinstance(v, tuple) else v for k, v in params_items}
    data, err = fetch(endpoint, params=params or None, timeout=STATS_TIMEOUT)
    if err:
        raise _ErrorDeAPI(err)
    return data


def fetch_estadisticas(endpoint: str, params: dict | None = None):
    """GET de una estadística, en caché y con un aviso de carga en su lugar
    mientras cuenta. Devuelve (data, error_msg), como `fetch`."""
    items = tuple(sorted((k, tuple(v) if isinstance(v, list) else v)
                         for k, v in (params or {}).items()))
    try:
        with st.spinner(TEXTO_CONTANDO, show_time=True):
            return _estadisticas_cacheadas(endpoint, items), None
    except _ErrorDeAPI as e:
        return None, str(e)


# El aviso de carga de las estadísticas; con el total del corpus, cuando se sabe.
TEXTO_CONTANDO = "Contando los mensajes…"


# ── Contenido ─────────────────────────────────────────────────────────────────
st.title("Mensajes")
st.caption(
    "Los mensajes de la base: un muestreo filtrado para leerlos de primera mano, "
    "y las estadísticas del corpus por año, red, foro e idioma."
)

redes_sociales = cargar_redes_sociales()
idiomas_disponibles, IDIOMA_SIN_DETECTAR = cargar_idiomas()
snapshots = cargar_snapshots()


@st.cache_data(ttl=300, show_spinner=False)
def cargar_resumen():
    """Totales del corpus y lo entrado en la última semana.

    TTL de cinco minutos: `/resumen` cuenta la tabla de mensajes entera
    (alrededor de un segundo) y la página se reejecuta con cada widget que se
    toca. Para un resumen, cinco minutos de atraso no cambian nada.
    """
    totales, err = fetch("/resumen")
    if err:
        return None, err
    desde = date.today() - timedelta(days=6)  # hoy incluido: 7 días
    semana, _ = fetch("/mensajes/conteo", params={"fecha_inicio": desde.isoformat()})
    return {**totales, "last_7_days": semana["cantidad"] if semana else None}, None


st.subheader(":blue[:material/database:] Resumen del corpus")
resumen, err_resumen = cargar_resumen()
if err_resumen:
    st.warning(f"No se pudo cargar el resumen del corpus: {err_resumen}")
elif resumen:
    activas = sum(1 for rs in redes_sociales if rs.get("enabled_sm"))
    total_mensajes = resumen.get("messages") or 0
    if total_mensajes:
        TEXTO_CONTANDO = f"Contando {total_mensajes / 1e6:.1f} M de mensajes…".replace(".", ",")
    sin_idioma = resumen.get("messages_without_language") or 0
    porcentaje = 100 * (total_mensajes - sin_idioma) / total_mensajes if total_mensajes else None
    # Con cinco sin detectar entre millones, redondear da 100,00 % y parece
    # que no falta ninguno.
    if porcentaje is None:
        texto_porcentaje = "—"
    elif sin_idioma and porcentaje > 99.99:
        texto_porcentaje = "> 99.99 %"
    else:
        texto_porcentaje = f"{porcentaje:.2f} %"
    ultimos = resumen.get("last_7_days")
    # Celeste lo que es el corpus; ámbar lo nuevo; verde lo que ya está procesado.
    cards = [
        ("blue", "forum", "Mensajes", f"{numero(total_mensajes)}", None),
        ("blue", "topic", "Threads", f"{numero(resumen.get('thread', 0))}", None),
        ("blue", "folder", "Foros", f"{numero(resumen.get('forum', 0))}", None),
        ("blue", "lan", "Redes activas", f"{activas} / {len(redes_sociales)}",
         "Redes sociales habilitadas para recolectar, sobre las registradas."),
        ("orange", "new_releases", "Últimos 7 días", f"{numero(ultimos)}" if ultimos is not None else "—",
         "Mensajes con fecha dentro de la última semana, hoy incluido."),
        ("green", "translate", "Con idioma detectado", texto_porcentaje,
         f"{numero(sin_idioma)} mensajes todavía sin detectar."),
    ]
    # Dos filas de tres: en seis columnas, "14,832,748" no entra.
    metric_row(cards[:3])
    metric_row(cards[3:], start=3)
st.space("small")

# Streamlit corre el contenido de todas las pestañas en cada corrida: sin esto,
# para mostrar Muestreo igual se contaba el corpus entero para Estadísticas e
# Idioma (minutos). Con `on_change="rerun"` las pestañas saben cuál está abierta
# (`.open`) y lo pesado de cada una se calcula sólo ahí. Los filtros se dibujan
# siempre: Idioma usa los de Estadísticas.
tab_muestreo, tab_stats, tab_idioma = st.tabs(["Muestreo", "Estadísticas", "Idioma"],
                                              key="mensajes_tab", on_change="rerun")

# ══════════════════════════════════════════════════════════════════════════════
# TAB 1 — MUESTREO FILTRADO
# ══════════════════════════════════════════════════════════════════════════════
with tab_muestreo:
    st.subheader(":blue[:material/casino:] Muestreo aleatorio de mensajes")
    st.caption(
        "Elegí un rango de fechas, una red social y una cantidad: la API devuelve "
        "esa cantidad de mensajes elegidos al azar entre los que cumplen el filtro."
    )

    # Fecha y red social viven FUERA del form a propósito: así Streamlit
    # re-ejecuta la página en cuanto el usuario los toca y podemos consultar
    # /mensajes/conteo en vivo, sin esperar a que aprete "Muestrear".
    col_f1, col_f2, col_f3 = st.columns([1, 1, 1])

    with col_f1:
        hoy = date.today()
        rango_fechas = st.date_input(
            "Rango de fechas",
            value=(hoy - timedelta(days=7), hoy),
            help="Se filtran mensajes con fecha dentro de este rango (inclusive).",
        )

    with col_f2:
        if redes_sociales:
            opciones_sm = ["Todas"] + [rs["name_sm"] for rs in redes_sociales]
            red_social_sel = st.selectbox("Red social", opciones_sm)
        else:
            st.caption(":material/info: No se pudo cargar el catálogo de redes sociales.")
            red_social_sel = "Todas"

    # date_input puede devolver una sola fecha si el usuario todavía no
    # terminó de elegir el rango; en ese caso no filtramos por fecha.
    fecha_inicio = fecha_fin = None
    if isinstance(rango_fechas, tuple) and len(rango_fechas) == 2:
        fecha_inicio, fecha_fin = rango_fechas
    elif isinstance(rango_fechas, date):
        fecha_inicio = fecha_fin = rango_fechas

    id_sm = None
    if red_social_sel != "Todas" and redes_sociales:
        id_sm = next(
            (rs["id_sm"] for rs in redes_sociales if rs["name_sm"] == red_social_sel),
            None,
        )

    # Segunda fila de filtros: snapshot, idioma y confianza. Van también fuera
    # del form, por lo mismo que fecha y red social — el conteo de arriba tiene
    # que reflejar el filtro completo, o el "hay N disponibles" hablaría de un
    # universo distinto del que se va a muestrear.
    col_snap, col_idioma, col_prob = st.columns([1, 1, 1])

    with col_snap:
        snapshots = cargar_snapshots()
        if snapshots:
            etiquetas_ss = {
                # El nombre solo no alcanza para elegir: dos cortes se
                # distinguen por cuántos mensajes agarran, no por cómo se
                # llaman.
                f"#{s['id_ss']} — {s['name_ss']} ({s.get('msg_qtty_ss') or '?'} msj)": s["id_ss"]
                for s in snapshots
            }
            snapshot_sel = st.selectbox(
                "Snapshot",
                ["Corpus completo"] + list(etiquetas_ss),
                help=(
                    "Acota la muestra al mismo corte que vería un run: los "
                    "mensajes hasta el `max_id_m_ss` del snapshot."
                ),
            )
            id_ss = etiquetas_ss.get(snapshot_sel)
        else:
            st.caption(":material/info: No hay snapshots registrados.")
            id_ss = None

    with col_idioma:
        opciones_idioma = idiomas_disponibles + [IDIOMA_SIN_DETECTAR]
        idiomas_sel = st.multiselect(
            "Idioma(s)",
            opciones_idioma,
            default=[],
            placeholder="Todos",
            format_func=lambda i: (
                "sin detectar" if i == IDIOMA_SIN_DETECTAR else i
            ),
            help=(
                "Vacío = todos. «sin detectar» son los que todavía no pasaron "
                "por la detección de idioma."
            ),
            key="idiomas_muestreo",
        )

    with col_prob:
        rango_prob = st.slider(
            "Confianza de la detección",
            min_value=0.0,
            max_value=1.0,
            value=RANGO_PROB_COMPLETO,
            step=0.05,
            help=(
                "Todo el rango = sin filtrar. Apenas se mueve, quedan afuera "
                "los mensajes sin probabilidad guardada: NULL no entra en "
                "ningún rango."
            ),
            key="prob_muestreo",
        )

    aviso_filtro_incompatible(idiomas_sel, IDIOMA_SIN_DETECTAR, rango_prob)

    # Los filtros que comparten el conteo y el muestreo se arman una sola vez:
    # si se escribieran dos veces, la primera diferencia entre las dos copias
    # haría que el número de arriba deje de describir a la muestra de abajo.
    filtros_extra = {}
    if id_ss is not None:
        filtros_extra["id_ss"] = id_ss
    if idiomas_sel:
        filtros_extra["idiomas"] = tuple(idiomas_sel)
    filtros_extra.update(params_de_probabilidad(rango_prob))

    if fecha_inicio and fecha_fin and fecha_inicio > fecha_fin:
        st.error("La fecha de inicio no puede ser posterior a la fecha de fin.")
        cantidad_disponible = 0
    else:
        params_conteo = dict(filtros_extra)
        if fecha_inicio:
            params_conteo["fecha_inicio"] = fecha_inicio.isoformat()
        if fecha_fin:
            params_conteo["fecha_fin"] = fecha_fin.isoformat()
        if id_sm is not None:
            params_conteo["id_sm"] = id_sm
        if id_ss is not None:
            params_conteo["id_ss"] = id_ss

        with st.spinner("Calculando mensajes disponibles..."):
            conteo, err_conteo = contar_mensajes_cacheado(tuple(sorted(params_conteo.items())))
        cantidad_disponible = conteo["cantidad"] if (conteo and not err_conteo) else None

        if err_conteo:
            st.warning(f"No se pudo calcular cuántos mensajes hay disponibles: {err_conteo}")
        elif cantidad_disponible == 0:
            st.info(
                "No hay mensajes que cumplan ese filtro. Probá ampliar el rango de "
                "fechas o cambiar la red social.",
                icon=":material/search_off:",
            )
        else:
            # El número en la key: al cambiar un filtro, la badge entra con un
            # salto (ver MOVIMIENTO_CSS), como el conteo de "Encolar" en Tareas.
            with st.container(key=f"conteo_v{cantidad_disponible}"):
                st.markdown(f":blue-badge[:material/forum: {numero(cantidad_disponible)} mensajes] "
                            ":gray[disponibles con este filtro]")

    # Un run no filtra por red social: crear la tarea sin ese filtro daría un
    # universo distinto del que se está mirando, así que se pide sacarlo.
    if st.button(
        "Crear tarea con estos filtros", icon=":material/add:",
        disabled=id_sm is not None,
        help=(
            "Las tareas no filtran por red social: elegí 'Todas' para crear una."
            if id_sm is not None else
            "Abre 'Encolar tarea' con estas fechas, snapshot, idiomas y confianza."
        ),
    ):
        prefill_task(
            id_ss=id_ss,
            fecha_inicio=fecha_inicio.isoformat() if fecha_inicio else None,
            fecha_fin=fecha_fin.isoformat() if fecha_fin else None,
            idiomas=list(idiomas_sel),
            **params_de_probabilidad(rango_prob),
        )
        st.switch_page("pages/Tareas.py")
    if id_sm is not None:
        st.caption(":material/info: Para crear una tarea con estos filtros, elegí 'Todas' en red social.")

    with st.form("form_muestreo"):
        tope = min(300, cantidad_disponible) if cantidad_disponible else 300

        if cantidad_disponible is not None and cantidad_disponible <= 1:
            # Con 0 o 1 mensaje disponible no hay rango que ofrecer: un
            # slider necesita min_value < max_value siempre, así que acá no
            # se puede mostrar. Directamente fijamos la cantidad.
            cantidad = cantidad_disponible
            if cantidad_disponible == 1:
                st.caption("Solo hay 1 mensaje disponible con este filtro: se va a mostrar ese.")
        elif cantidad_disponible is not None and cantidad_disponible < 5:
            # Entre 2 y 4 disponibles: slider de paso 1, tope siempre ≥2.
            cantidad = st.slider(
                "Cantidad a muestrear",
                min_value=1,
                max_value=tope,
                value=tope,
                step=1,
            )
        else:
            tope = max(tope, 5)
            valor_default = min(30, tope)
            cantidad = st.slider(
                "Cantidad a muestrear",
                min_value=5,
                max_value=tope,
                value=valor_default,
                step=5,
            )

        submitted = st.form_submit_button(
            "Muestrear", icon=":material/casino:", type="primary",
            width="stretch",
            disabled=bool(cantidad_disponible == 0),
        )

    if submitted:
        params = {"cantidad": cantidad, **filtros_extra}
        # `idiomas` viaja como tupla por el caché del conteo; `requests` la
        # repite igual que a una lista (`?idiomas=es&idiomas=pt`).
        if "idiomas" in params:
            params["idiomas"] = list(params["idiomas"])
        if fecha_inicio:
            params["fecha_inicio"] = fecha_inicio.isoformat()
        if fecha_fin:
            params["fecha_fin"] = fecha_fin.isoformat()
        if id_sm is not None:
            params["id_sm"] = id_sm
        if id_ss is not None:
            params["id_ss"] = id_ss

        with st.spinner("Muestreando mensajes..."):
            # Timeout más generoso que el default: aunque la query ya está
            # optimizada para no ordenar texto completo, en un corpus muy
            # grande sin filtro de fecha puede seguir tardando más de 15s.
            resultados, err = fetch("/mensajes/muestreo", params=params, timeout=45)

        if err:
            st.error(err)
        elif not resultados:
            st.info(
                "No se encontraron mensajes que cumplan ese filtro. "
                "Probá ampliar el rango de fechas o cambiar la red social.",
                icon=":material/search_off:",
            )
        else:
            st.session_state["muestreo_resultados"] = resultados
            st.session_state["muestreo_params"] = params

    # Mostramos el último resultado guardado en sesión, así el bloque de
    # resultados no desaparece si el usuario interactúa con otra parte de la
    # página (por ejemplo cambia de tab y vuelve).
    resultados = st.session_state.get("muestreo_resultados")
    if resultados:
        st.space("small")
        df = pd.DataFrame(resultados)

        # `dropna()` antes de contar los idiomas: los "sin detectar" no son un
        # idioma más, y sumarlos acá inflaría el número.
        cards = [
            ("blue", "forum", "Mensajes en la muestra", len(df)),
            ("blue", "folder", "Foros representados", df["foro"].nunique() if not df.empty else 0),
            ("blue", "topic", "Threads representados", df["thread"].nunique() if not df.empty else 0),
            ("green", "translate", "Idiomas en la muestra", df["idioma"].dropna().nunique() if not df.empty else 0),
        ]
        metric_row(cards, "tarjeta_muestra_")

        # Una muestra que no se puede leer por confianza no sirve para lo que
        # se usa: ver con los propios ojos qué clasificó el detector en la zona
        # dudosa. Por eso idioma y probabilidad van en la tabla aunque no se
        # haya filtrado por ellos.
        st.caption("Vista general (tabla) — expandí un mensaje para ver el texto completo.")
        st.dataframe(
            df[["id_m", "red_social", "foro", "thread", "fecha",
                "idioma", "probabilidad", "mensaje"]],
            width="stretch",
            hide_index=True,
            column_config={
                "idioma": st.column_config.TextColumn("Idioma", width="small"),
                "probabilidad": st.column_config.NumberColumn(
                    "Confianza",
                    format="%.2f",
                    help="Vacío = el mensaje todavía no pasó por la detección.",
                ),
                "mensaje": st.column_config.TextColumn("mensaje", width="large"),
            },
        )

        with st.expander("Ver mensajes en detalle", icon=":material/article:"):
            for m in resultados:
                # Sin idioma detectado se escribe así y no con un guión suelto:
                # en una línea de metadatos, un "—" se confunde con un separador.
                idioma = m.get("idioma") or "sin detectar"
                prob = m.get("probabilidad")
                confianza = f" · {prob:.2f}" if prob is not None else ""
                with st.container(border=True):
                    st.caption(f"#{m['id_m']} · {m['red_social']} › {m['foro']} › {m['thread']} · "
                               f"{m['fecha']} · {idioma}{confianza}")
                    # `st.text`: el mensaje tal cual, sin que Markdown interprete
                    # asteriscos, guiones o enlaces del texto del usuario.
                    st.text(str(m["mensaje"]))

        csv_muestra = df.to_csv(index=False).encode("utf-8")
        col_desc1, col_desc2 = st.columns([1, 1])

        with col_desc1:
            st.download_button(
                "Descargar muestra (CSV)", icon=":material/download:",
                data=csv_muestra,
                file_name="muestreo_mensajes.csv",
                mime="text/csv",
                width="stretch",
                help="Solo los mensajes que se ven arriba (la muestra al azar de la última corrida).",
            )

        with col_desc2:
            # A diferencia de la muestra, esto trae TODO el universo que
            # cumple los filtros actuales (fecha, red social y snapshot),
            # sin el tope de la cantidad muestreada. Se resuelve en dos
            # pasos: un botón dispara la descarga completa desde la API y
            # guarda los bytes en sesión, recién ahí se puede mostrar el
            # `download_button` real (necesita los datos ya listos al
            # momento de renderizarse).
            if st.button(
                "Preparar descarga completa (CSV)", icon=":material/inventory:",
                width="stretch",
                help="Trae TODOS los mensajes que cumplen el filtro actual, no solo la muestra.",
            ):
                # Mismo criterio que `filtros_extra` más arriba: la descarga
                # completa tiene que respetar TODOS los filtros vigentes
                # (fecha, red social, snapshot, idioma y confianza), no solo
                # los tres primeros — si no, el CSV completo describe un
                # universo más amplio que el que el usuario ve en pantalla.
                params_exportacion = dict(filtros_extra)
                if fecha_inicio:
                    params_exportacion["fecha_inicio"] = fecha_inicio.isoformat()
                if fecha_fin:
                    params_exportacion["fecha_fin"] = fecha_fin.isoformat()
                if id_sm is not None:
                    params_exportacion["id_sm"] = id_sm
                if id_ss is not None:
                    params_exportacion["id_ss"] = id_ss

                with st.spinner("Exportando el universo completo de mensajes..."):
                    csv_completo, err_exportacion = descargar_csv_completo(params_exportacion)

                if err_exportacion:
                    st.error(err_exportacion)
                    st.session_state.pop("exportacion_csv", None)
                else:
                    st.session_state["exportacion_csv"] = csv_completo

            csv_completo = st.session_state.get("exportacion_csv")
            if csv_completo:
                st.download_button(
                    "Descargar CSV completo", icon=":material/download:",
                    data=csv_completo,
                    file_name="mensajes_exportados.csv",
                    mime="text/csv",
                    width="stretch",
                )

# ══════════════════════════════════════════════════════════════════════════════
# TAB 2 — ESTADÍSTICAS
# ══════════════════════════════════════════════════════════════════════════════
with tab_stats:
    st.subheader(":blue[:material/query_stats:] Estadísticas del corpus")

    col_filtro, col_fecha_stats = st.columns([1, 1])
    with col_filtro:
        if redes_sociales:
            opciones_sm_stats = ["Todas"] + [rs["name_sm"] for rs in redes_sociales]
            red_social_stats = st.selectbox(
                "Filtrar por red social", opciones_sm_stats, key="filtro_red_stats"
            )
        else:
            red_social_stats = "Todas"

    with col_fecha_stats:
        # Sin valor por defecto: a diferencia del muestreo, acá "sin fecha"
        # significa "todo el histórico", que es un caso de uso válido y
        # frecuente para estadísticas (no queremos forzar un último año).
        rango_fechas_stats = st.date_input(
            "Franja de fechas (opcional)",
            value=(),
            help="Dejá vacío para ver el total histórico. Aplica a los gráficos por red social/foro.",
            key="rango_fechas_stats",
        )

    fecha_inicio_stats = fecha_fin_stats = None
    if isinstance(rango_fechas_stats, tuple) and len(rango_fechas_stats) == 2:
        fecha_inicio_stats, fecha_fin_stats = rango_fechas_stats
    elif isinstance(rango_fechas_stats, date):
        fecha_inicio_stats = fecha_fin_stats = rango_fechas_stats

    if fecha_inicio_stats and fecha_fin_stats and fecha_inicio_stats > fecha_fin_stats:
        st.error("La fecha de inicio no puede ser posterior a la fecha de fin.")
        fecha_inicio_stats = fecha_fin_stats = None

    id_sm_stats = None
    if red_social_stats != "Todas" and redes_sociales:
        id_sm_stats = next(
            (rs["id_sm"] for rs in redes_sociales if rs["name_sm"] == red_social_stats),
            None,
        )

    # Lo pesado, sólo con la pestaña abierta (ver la nota de las pestañas).
    if tab_stats.open:
        col_anio, col_red = st.columns(2)

        # ── Mensajes por año: la dona y la lista, en orden de año ──────────────
        with col_anio:
            st.markdown("**Mensajes por año**")
            params_anio = {}
            if id_sm_stats is not None:
                params_anio["id_sm"] = id_sm_stats
            if fecha_inicio_stats:
                params_anio["fecha_inicio"] = fecha_inicio_stats.isoformat()
            if fecha_fin_stats:
                params_anio["fecha_fin"] = fecha_fin_stats.isoformat()
            stats_anio, err_anio = fetch_estadisticas("/mensajes/estadisticas/por-anio", params_anio)

            if err_anio:
                st.error(err_anio)
            elif not stats_anio:
                st.info("No hay datos para graficar.")
            else:
                df_anio = pd.DataFrame(stats_anio).sort_values("anio")
                anios = df_anio["anio"].astype(str).tolist()
                cantidades = df_anio["cantidad"].astype(int).tolist()
                # Los años tienen orden: una escala, del más viejo (tenue) al más
                # nuevo (intenso), en vez de colores sueltos que se repiten.
                colores_anio = chart_sequential(len(anios))
                st.plotly_chart(dona(anios, cantidades, colores_anio), width="stretch", config=SIN_BARRA)
                st.markdown(lista(anios, cantidades, colores_anio), unsafe_allow_html=True)

        # ── Mensajes por red social, o por foro si hay una red elegida ─────────
        with col_red:
            params_red = {}
            if fecha_inicio_stats:
                params_red["fecha_inicio"] = fecha_inicio_stats.isoformat()
            if fecha_fin_stats:
                params_red["fecha_fin"] = fecha_fin_stats.isoformat()

            if id_sm_stats is not None:
                # Con una red social puntual elegida, un gráfico "por red social"
                # sería un solo gajo contra sí mismo, así que en vez de eso
                # bajamos un nivel: mostramos cómo se reparten sus mensajes
                # entre sus distintos foros.
                st.markdown(f"**Mensajes por foro — {red_social_stats}**")
                params_foro = {**params_red, "id_sm": id_sm_stats}
                stats_red, err_red = fetch_estadisticas("/mensajes/estadisticas/por-foro", params_foro)
                campo_nombre = "foro"
            else:
                st.markdown("**Mensajes por red social**")
                stats_red, err_red = fetch_estadisticas("/mensajes/estadisticas/por-red-social", params_red)
                campo_nombre = "red_social"

            if err_red:
                st.error(err_red)
            elif not stats_red:
                st.info("No hay datos para graficar con este filtro.")
            else:
                df_red = pd.DataFrame(stats_red).sort_values("cantidad", ascending=False)
                nombres = df_red[campo_nombre].astype(str).tolist()
                cantidades = df_red["cantidad"].astype(int).tolist()
                # Por red social, cada una con su color de siempre; por foro, la
                # paleta del tema.
                paleta = chart_colors()
                colores_red = ([color_red(n, i) for i, n in enumerate(nombres)] if campo_nombre == "red_social"
                               else [paleta[i % len(paleta)] for i in range(len(nombres))])
                st.plotly_chart(dona(nombres, cantidades, colores_red), width="stretch", config=SIN_BARRA)
                st.markdown(lista(nombres, cantidades, colores_red), unsafe_allow_html=True)

        st.space("small")

        # ── Vista alternativa en barras, útil cuando hay muchos años ───────────
        if stats_anio and not err_anio:
            with st.expander("Ver mensajes por año como barras (más legible con muchos años)",
                             icon=":material/bar_chart:"):
                df_anio_bar = pd.DataFrame(stats_anio)
                fig_bar = px.bar(df_anio_bar, x="anio", y="cantidad")
                fig_bar.update_layout(**CHART_LAYOUT, xaxis_title="Año", yaxis_title="Mensajes")
                st.plotly_chart(fig_bar, width="stretch")


# ══════════════════════════════════════════════════════════════════════════════
# TAB 3 — IDIOMA
# ══════════════════════════════════════════════════════════════════════════════
# Reusa los filtros de `tab_stats` (`id_sm_stats`, `fecha_inicio_stats`,
# `fecha_fin_stats`) en vez de duplicar los widgets: Streamlit re-ejecuta el
# script entero en cada rerun, así que esas variables ya están calculadas para
# cuando se llega acá. Dos selectores de fecha en la misma página, además de
# ocupar lugar, invitan a dejarlos desincronizados sin querer.
with tab_idioma:
    st.subheader(":green[:material/translate:] Idioma detectado")
    st.caption(
        "Distribución de `language_m` sobre los mensajes que ya pasaron por "
        "detección de idioma. La red social y las fechas se toman de la "
        "pestaña de Estadísticas; el idioma y la confianza se filtran acá."
    )
    # Los filtros que vienen de Estadísticas, a la vista: sin esto, una red
    # elegida allá achica los números de acá sin que se note por qué.
    inherited = []
    if id_sm_stats is not None:
        inherited.append(f":blue-badge[:material/lan: red social: {red_social_stats}]")
    if fecha_inicio_stats or fecha_fin_stats:
        desde = fecha_inicio_stats.strftime("%d/%m/%Y") if fecha_inicio_stats else "el principio"
        hasta = fecha_fin_stats.strftime("%d/%m/%Y") if fecha_fin_stats else "hoy"
        inherited.append(f":blue-badge[:material/calendar_month: fechas: {desde} a {hasta}]")
    st.markdown(("Filtros de Estadísticas: " + " ".join(inherited)) if inherited
                else ":gray-badge[sin filtros de Estadísticas: todo el corpus]")

    col_idioma_f, col_prob_f = st.columns([2, 1])

    with col_idioma_f:
        idiomas_stats = st.multiselect(
            "Idioma(s)",
            idiomas_disponibles,
            default=[],
            placeholder="Todos",
            help=(
                "Vacío = todos los idiomas detectados. «Sin detectar» no "
                "aparece acá: no es un idioma, es trabajo pendiente, y en un "
                "gráfico de distribución pasaría por uno más."
            ),
            key="idiomas_stats",
        )

    with col_prob_f:
        rango_prob_stats = st.slider(
            "Confianza de la detección",
            min_value=0.0,
            max_value=1.0,
            value=RANGO_PROB_COMPLETO,
            step=0.05,
            help=(
                "Acota a los mensajes detectados con esa confianza. Las "
                "cantidades de abajo pasan a ser las de ese rango."
            ),
            key="prob_stats",
        )

    # Lo pesado, sólo con la pestaña abierta (ver la nota de las pestañas).
    if tab_idioma.open:
        params_idioma = {}
        if id_sm_stats is not None:
            params_idioma["id_sm"] = id_sm_stats
        if fecha_inicio_stats:
            params_idioma["fecha_inicio"] = fecha_inicio_stats.isoformat()
        if fecha_fin_stats:
            params_idioma["fecha_fin"] = fecha_fin_stats.isoformat()
        if idiomas_stats:
            params_idioma["idiomas"] = idiomas_stats
        params_idioma.update(params_de_probabilidad(rango_prob_stats))

        if rango_prob_stats != RANGO_PROB_COMPLETO:
            st.info(
                f"Filtrando por confianza entre {rango_prob_stats[0]:.2f} y "
                f"{rango_prob_stats[1]:.2f}. Los mensajes sin probabilidad guardada "
                "quedan afuera: una confianza NULL no entra en ningún rango.",
                icon=":material/info:",
            )

        stats_idioma, err_idioma = fetch_estadisticas("/mensajes/estadisticas/por-idioma", params_idioma)

        if err_idioma:
            st.error(err_idioma)
        elif not stats_idioma:
            st.info(
                "No hay mensajes con idioma detectado para este filtro. Si la "
                "base tiene mensajes, puede que todavía no haya corrido "
                "`detectLanguage.py` de la rama exp/lang-detect sobre ellos."
            )
        else:
            df_idioma = pd.DataFrame(stats_idioma)
            total_idioma = int(df_idioma["cantidad"].sum())

            cards = [
                ("green", "forum", "Mensajes con idioma", f"{numero(total_idioma)}"),
                ("green", "translate", "Idiomas distintos", df_idioma["idioma"].nunique()),
                ("green", "emoji_events", "Más frecuente", str(df_idioma.iloc[0]["idioma"])),
            ]
            metric_row(cards, "tarjeta_idioma_")

            fig_idioma = px.bar(
                df_idioma.sort_values("cantidad", ascending=False),
                x="idioma",
                y="cantidad",
                text="cantidad",
            )
            fig_idioma.update_traces(textposition="outside")
            fig_idioma.update_layout(**CHART_LAYOUT, xaxis_title="Idioma", yaxis_title="Mensajes")
            st.plotly_chart(fig_idioma, width="stretch")

            # `probabilidad_promedio` puede venir en None si esas filas todavía no
            # tienen probabilidad guardada (detección vieja): se muestra vacío en
            # vez de un 0, que se leería como "detección malísima".
            df_tabla = df_idioma.copy()
            df_tabla["porcentaje"] = 100 * df_tabla["cantidad"] / total_idioma
            st.dataframe(
                con_miles(df_tabla[["idioma", "cantidad", "porcentaje", "probabilidad_promedio"]], ["cantidad"]),
                width="stretch",
                hide_index=True,
                column_config={
                    "idioma": st.column_config.TextColumn("Idioma"),
                    "cantidad": st.column_config.NumberColumn("Mensajes"),
                    "porcentaje": st.column_config.ProgressColumn(
                        "%", format="%.1f%%", min_value=0.0, max_value=100.0, color="green"),
                    "probabilidad_promedio": st.column_config.NumberColumn(
                        "Confianza promedio", format="%.2f"
                    ),
                },
            )
            st.caption(
                "La confianza promedio es el promedio de `language_probability_m` "
                "de ese idioma dentro del filtro aplicado."
            )

        st.space("small")

        # ── Distribución de la confianza ──────────────────────────────────────
        # El promedio de arriba esconde la forma del reparto: 0,85 puede ser todo
        # junto en 0,85, o mitad en 0,99 y mitad en 0,6. Son dos situaciones que
        # piden umbrales distintos, y la única manera de distinguirlas es ver
        # cuántos mensajes cayeron en cada tramo.
        st.markdown(":green[:material/straighten:] **Distribución de la probabilidad**")
        st.caption(
            "Cuántos mensajes detectó el clasificador con cada nivel de confianza, "
            "con los mismos filtros de arriba."
        )

        distribucion, err_dist = fetch_estadisticas(
            "/mensajes/estadisticas/distribucion-probabilidad", params_idioma)

        if err_dist:
            st.error(err_dist)
        elif not distribucion or not distribucion.get("total"):
            st.info("No hay mensajes con idioma detectado para este filtro.")
        else:
            df_dist = pd.DataFrame(distribucion["tramos"])
            total_dist = int(distribucion["total"])

            col_tabla, col_graf = st.columns([1.2, 1])

            with col_tabla:
                st.dataframe(
                    con_miles(df_dist[["etiqueta", "cantidad", "porcentaje", "acumulado_desde"]],
                              ["cantidad", "acumulado_desde"]),
                    width="stretch",
                    hide_index=True,
                    column_config={
                        "etiqueta": st.column_config.TextColumn("Tramo de confianza"),
                        "cantidad": st.column_config.NumberColumn("Mensajes"),
                        "porcentaje": st.column_config.NumberColumn("%", format="%.1f%%"),
                        "acumulado_desde": st.column_config.NumberColumn(
                            "Acumulado ≥",
                            help=(
                                "Mensajes en este tramo y en todos los de más "
                                "confianza: con cuántos te quedás si cortás acá."
                            ),
                        ),
                    },
                )
                st.caption(
                    f"Total con idioma detectado: {numero(total_dist)}"
                    + ". El último tramo incluye el 1,00; «sin confianza guardada» "
                    "son filas con idioma pero sin probabilidad (detección vieja) y "
                    "por eso no entran en el acumulado."
                )

            with col_graf:
                # Sólo los tramos reales: la barra de "sin confianza guardada" no
                # tiene lugar en un eje que va de 0 a 1, y ponerla al costado la
                # haría parecer el tramo más bajo.
                df_barras = df_dist[df_dist["tramo"] >= 0].sort_values("tramo")
                fig_dist = px.bar(df_barras, x="etiqueta", y="cantidad")
                fig_dist.update_layout(**CHART_LAYOUT, xaxis_title="Confianza", yaxis_title="Mensajes")
                st.plotly_chart(fig_dist, width="stretch")
