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
from components.sidebar import render_sidebar
from components.tasks import prefill_task

API_BASE = os.getenv("API_BASE_URL", "http://api:8404")

st.set_page_config(
    page_title="Mensajes — uy-social",
    page_icon="💬",
    layout="wide",
    initial_sidebar_state="expanded",
)

# Paleta compartida con el resto del dashboard, para que los gráficos no
# desentonen con el fondo oscuro.
PLOTLY_TEMPLATE = "plotly_dark"
COLOR_SEQUENCE = px.colors.qualitative.Set2

# ── Estilos específicos de esta página ────────────────────────────────────────────
st.markdown(
    """
    <style>
    .stApp { background-color: #0f172a; }
    h1, h2, h3 { color: #f1f5f9 !important; }
    p, label, span { color: #cbd5e1; }

    div[data-testid="stButton"] > button {
        background: linear-gradient(135deg,#3b82f6,#2563eb);
        color:white;
        border:none;
        border-radius:8px;
        font-weight:600;
    }
    div[data-testid="stButton"] > button:hover {
        background: linear-gradient(135deg,#2563eb,#1d4ed8);
    }

    .mensaje-card {
        background:#1e293b;
        border:1px solid #334155;
        border-radius:10px;
        padding:.9rem 1.1rem;
        margin-bottom:.6rem;
    }
    .mensaje-card .meta { color:#60a5fa; font-size:.78rem; margin-bottom:.35rem; }
    .mensaje-card .texto { color:#e2e8f0; font-size:.9rem; }
    </style>
    """,
    unsafe_allow_html=True,
)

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


# ── Contenido ─────────────────────────────────────────────────────────────────
st.title("💬 Explorador de Mensajes")
st.markdown(
    "Navegá los **mensajes** almacenados en la base de datos: hacé un "
    "**muestreo filtrado** para una visión general rápida, o mirá las "
    "**estadísticas** agregadas del corpus."
)
st.divider()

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


st.subheader("📈 Resumen del corpus")
resumen, err_resumen = cargar_resumen()
if err_resumen:
    st.warning(f"No se pudo cargar el resumen del corpus: {err_resumen}")
elif resumen:
    activas = sum(1 for rs in redes_sociales if rs.get("enabled_sm"))
    total_mensajes = resumen.get("messages") or 0
    sin_idioma = resumen.get("messages_without_language") or 0
    c1, c2, c3, c4, c5, c6 = st.columns(6)
    c1.metric("💬 Mensajes", f"{total_mensajes:,}")
    c2.metric("🗂️ Threads", f"{resumen.get('thread', 0):,}")
    c3.metric("🏛️ Foros", f"{resumen.get('forum', 0):,}")
    c4.metric(
        "🌐 Redes activas",
        f"{activas} / {len(redes_sociales)}",
        help="Redes sociales habilitadas para scrapear, sobre las registradas.",
    )
    c5.metric(
        "🆕 Últimos 7 días",
        f"{resumen['last_7_days']:,}" if resumen.get("last_7_days") is not None else "—",
        help="Mensajes con fecha dentro de la última semana, hoy incluido.",
    )
    porcentaje = 100 * (total_mensajes - sin_idioma) / total_mensajes if total_mensajes else None
    # Con cinco sin detectar entre millones, redondear da 100,00 % y parece
    # que no falta ninguno.
    if porcentaje is None:
        texto_porcentaje = "—"
    elif sin_idioma and porcentaje > 99.99:
        texto_porcentaje = "> 99.99 %"
    else:
        texto_porcentaje = f"{porcentaje:.2f} %"
    c6.metric(
        "🗣️ Con idioma detectado",
        texto_porcentaje,
        help=f"{sin_idioma:,} mensajes todavía sin detectar.",
    )
st.divider()

tab_muestreo, tab_stats, tab_idioma = st.tabs(
    ["🎲 Muestreo", "📊 Estadísticas", "🌐 Idioma"]
)

# ══════════════════════════════════════════════════════════════════════════════
# TAB 1 — MUESTREO FILTRADO
# ══════════════════════════════════════════════════════════════════════════════
with tab_muestreo:
    st.subheader("🎲 Muestreo aleatorio de mensajes")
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
            st.caption("ℹ️ No se pudo cargar el catálogo de redes sociales.")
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
            st.caption("ℹ️ No hay snapshots registrados.")
            id_ss = None

    with col_idioma:
        opciones_idioma = idiomas_disponibles + [IDIOMA_SIN_DETECTAR]
        idiomas_sel = st.multiselect(
            "Idioma(s)",
            opciones_idioma,
            default=[],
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
                icon="🔎",
            )
        else:
            st.metric("💬 Mensajes disponibles con este filtro", f"{cantidad_disponible:,}".replace(",", "."))

    # Un run no filtra por red social: crear la tarea sin ese filtro daría un
    # universo distinto del que se está mirando, así que se pide sacarlo.
    if st.button(
        "➕ Crear tarea con estos filtros",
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
        st.caption("ℹ️ Para crear una tarea con estos filtros, elegí 'Todas' en red social.")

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
            "🎲 Muestrear",
            use_container_width=True,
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
                icon="🔎",
            )
        else:
            st.session_state["muestreo_resultados"] = resultados
            st.session_state["muestreo_params"] = params

    # Mostramos el último resultado guardado en sesión, así el bloque de
    # resultados no desaparece si el usuario interactúa con otra parte de la
    # página (por ejemplo cambia de tab y vuelve).
    resultados = st.session_state.get("muestreo_resultados")
    if resultados:
        st.divider()
        df = pd.DataFrame(resultados)

        c1, c2, c3, c4 = st.columns(4)
        c1.metric("💬 Mensajes en la muestra", len(df))
        if not df.empty:
            c2.metric("🏛️ Foros representados", df["foro"].nunique())
            c3.metric("🗂️ Threads representados", df["thread"].nunique())
            # `dropna()` antes de contar: los "sin detectar" no son un idioma
            # más, y sumarlos acá inflaría el número.
            c4.metric("🗣️ Idiomas en la muestra", df["idioma"].dropna().nunique())

        # Una muestra que no se puede leer por confianza no sirve para lo que
        # se usa: ver con los propios ojos qué clasificó el detector en la zona
        # dudosa. Por eso idioma y probabilidad van en la tabla aunque no se
        # haya filtrado por ellos.
        st.caption("Vista general (tabla) — expandí un mensaje para ver el texto completo.")
        st.dataframe(
            df[["id_m", "red_social", "foro", "thread", "fecha",
                "idioma", "probabilidad", "mensaje"]],
            use_container_width=True,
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

        with st.expander("📄 Ver mensajes en detalle (tarjetas)"):
            for m in resultados:
                # Sin idioma detectado se escribe así y no con un guión suelto:
                # en una tarjeta de texto libre, un "—" se confunde con el
                # separador de la línea de metadatos.
                idioma = m.get("idioma") or "sin detectar"
                prob = m.get("probabilidad")
                confianza = f" ({prob:.2f})" if prob is not None else ""
                st.markdown(
                    f"""
                    <div class='mensaje-card'>
                        <div class='meta'>
                            #{m['id_m']} &nbsp;|&nbsp; {escape(str(m['red_social']))} &nbsp;›&nbsp;
                            {escape(str(m['foro']))} &nbsp;›&nbsp; {escape(str(m['thread']))} &nbsp;|&nbsp; {escape(str(m['fecha']))}
                            &nbsp;|&nbsp; 🗣️ {escape(idioma)}{escape(confianza)}
                        </div>
                        <div class='texto'>{escape(str(m['mensaje']))}</div>
                    </div>
                    """,
                    unsafe_allow_html=True,
                )

        csv_muestra = df.to_csv(index=False).encode("utf-8")
        col_desc1, col_desc2 = st.columns([1, 1])

        with col_desc1:
            st.download_button(
                "⬇️ Descargar muestra (CSV)",
                data=csv_muestra,
                file_name="muestreo_mensajes.csv",
                mime="text/csv",
                use_container_width=True,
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
                "📦 Preparar descarga completa (CSV)",
                use_container_width=True,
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
                    "⬇️ Descargar CSV completo",
                    data=csv_completo,
                    file_name="mensajes_exportados.csv",
                    mime="text/csv",
                    use_container_width=True,
                )

# ══════════════════════════════════════════════════════════════════════════════
# TAB 2 — ESTADÍSTICAS
# ══════════════════════════════════════════════════════════════════════════════
with tab_stats:
    st.subheader("📊 Estadísticas del corpus")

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

    col_anio, col_red = st.columns(2)

    # ── Mensajes por año (pie chart) ───────────────────────────────────────
    with col_anio:
        st.markdown("**Mensajes por año**")
        params_anio = {}
        if id_sm_stats is not None:
            params_anio["id_sm"] = id_sm_stats
        if fecha_inicio_stats:
            params_anio["fecha_inicio"] = fecha_inicio_stats.isoformat()
        if fecha_fin_stats:
            params_anio["fecha_fin"] = fecha_fin_stats.isoformat()
        stats_anio, err_anio = fetch("/mensajes/estadisticas/por-anio", params=params_anio or None, timeout=30)

        if err_anio:
            st.error(err_anio)
        elif not stats_anio:
            st.info("No hay datos para graficar.")
        else:
            df_anio = pd.DataFrame(stats_anio)
            df_anio["anio"] = df_anio["anio"].astype(str)
            fig_anio = px.pie(
                df_anio,
                names="anio",
                values="cantidad",
                hole=0.35,
                template=PLOTLY_TEMPLATE,
                color_discrete_sequence=COLOR_SEQUENCE,
            )
            fig_anio.update_traces(textinfo="percent+label")
            fig_anio.update_layout(
                paper_bgcolor="rgba(0,0,0,0)",
                plot_bgcolor="rgba(0,0,0,0)",
                margin=dict(t=10, b=10, l=10, r=10),
                legend_title_text="Año",
            )
            st.plotly_chart(fig_anio, use_container_width=True)
            st.caption(f"Total: {int(df_anio['cantidad'].sum()):,} mensajes".replace(",", "."))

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
            stats_red, err_red = fetch("/mensajes/estadisticas/por-foro", params=params_foro, timeout=30)
            campo_nombre, etiqueta_legenda = "foro", "Foro"
        else:
            st.markdown("**Mensajes por red social**")
            stats_red, err_red = fetch(
                "/mensajes/estadisticas/por-red-social",
                params=params_red or None,
                timeout=30,
            )
            campo_nombre, etiqueta_legenda = "red_social", "Red social"

        if err_red:
            st.error(err_red)
        elif not stats_red:
            st.info("No hay datos para graficar con este filtro.")
        else:
            df_red = pd.DataFrame(stats_red)
            fig_red = px.pie(
                df_red,
                names=campo_nombre,
                values="cantidad",
                hole=0.35,
                template=PLOTLY_TEMPLATE,
                color_discrete_sequence=COLOR_SEQUENCE,
            )
            fig_red.update_traces(textinfo="percent+label")
            fig_red.update_layout(
                paper_bgcolor="rgba(0,0,0,0)",
                plot_bgcolor="rgba(0,0,0,0)",
                margin=dict(t=10, b=10, l=10, r=10),
                legend_title_text=etiqueta_legenda,
            )
            st.plotly_chart(fig_red, use_container_width=True)
            st.caption(f"Total: {int(df_red['cantidad'].sum()):,} mensajes".replace(",", "."))

    st.divider()

    # ── Vista alternativa en barras, útil cuando hay muchos años ───────────
    if stats_anio and not err_anio:
        with st.expander("📈 Ver mensajes por año como barras (más legible con muchos años)"):
            df_anio_bar = pd.DataFrame(stats_anio)
            fig_bar = px.bar(
                df_anio_bar,
                x="anio",
                y="cantidad",
                template=PLOTLY_TEMPLATE,
                color_discrete_sequence=COLOR_SEQUENCE,
            )
            fig_bar.update_layout(
                paper_bgcolor="rgba(0,0,0,0)",
                plot_bgcolor="rgba(0,0,0,0)",
                margin=dict(t=10, b=10, l=10, r=10),
                xaxis_title="Año",
                yaxis_title="Mensajes",
            )
            st.plotly_chart(fig_bar, use_container_width=True)


# ══════════════════════════════════════════════════════════════════════════════
# TAB 3 — IDIOMA
# ══════════════════════════════════════════════════════════════════════════════
# Reusa los filtros de `tab_stats` (`id_sm_stats`, `fecha_inicio_stats`,
# `fecha_fin_stats`) en vez de duplicar los widgets: Streamlit re-ejecuta el
# script entero en cada rerun, así que esas variables ya están calculadas para
# cuando se llega acá. Dos selectores de fecha en la misma página, además de
# ocupar lugar, invitan a dejarlos desincronizados sin querer.
with tab_idioma:
    st.subheader("🌐 Idioma detectado")
    st.caption(
        "Distribución de `language_m` sobre los mensajes que ya pasaron por "
        "detección de idioma. La red social y las fechas se toman de la "
        "pestaña de Estadísticas; el idioma y la confianza se filtran acá."
    )

    col_idioma_f, col_prob_f = st.columns([2, 1])

    with col_idioma_f:
        idiomas_stats = st.multiselect(
            "Idioma(s)",
            idiomas_disponibles,
            default=[],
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
            icon="ℹ️",
        )

    stats_idioma, err_idioma = fetch(
        "/mensajes/estadisticas/por-idioma",
        params=params_idioma or None,
        timeout=30,
    )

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

        c1, c2, c3 = st.columns(3)
        c1.metric("💬 Mensajes con idioma", f"{total_idioma:,}".replace(",", "."))
        c2.metric("🗣️ Idiomas distintos", df_idioma["idioma"].nunique())
        c3.metric("🥇 Más frecuente", str(df_idioma.iloc[0]["idioma"]))

        fig_idioma = px.bar(
            df_idioma.sort_values("cantidad", ascending=False),
            x="idioma",
            y="cantidad",
            text="cantidad",
            template=PLOTLY_TEMPLATE,
            color_discrete_sequence=COLOR_SEQUENCE,
        )
        fig_idioma.update_traces(textposition="outside")
        fig_idioma.update_layout(
            paper_bgcolor="rgba(0,0,0,0)",
            plot_bgcolor="rgba(0,0,0,0)",
            margin=dict(t=10, b=10, l=10, r=10),
            xaxis_title="Idioma",
            yaxis_title="Mensajes",
        )
        st.plotly_chart(fig_idioma, use_container_width=True)

        # `probabilidad_promedio` puede venir en None si esas filas todavía no
        # tienen probabilidad guardada (detección vieja): se muestra vacío en
        # vez de un 0, que se leería como "detección malísima".
        df_tabla = df_idioma.copy()
        df_tabla["porcentaje"] = 100 * df_tabla["cantidad"] / total_idioma
        st.dataframe(
            df_tabla[["idioma", "cantidad", "porcentaje", "probabilidad_promedio"]],
            use_container_width=True,
            hide_index=True,
            column_config={
                "idioma": st.column_config.TextColumn("Idioma"),
                "cantidad": st.column_config.NumberColumn("Mensajes", format="%d"),
                "porcentaje": st.column_config.NumberColumn("%", format="%.1f%%"),
                "probabilidad_promedio": st.column_config.NumberColumn(
                    "Confianza promedio", format="%.2f"
                ),
            },
        )
        st.caption(
            "La confianza promedio es el promedio de `language_probability_m` "
            "de ese idioma dentro del filtro aplicado."
        )

    st.divider()

    # ── Distribución de la confianza ──────────────────────────────────────
    # El promedio de arriba esconde la forma del reparto: 0,85 puede ser todo
    # junto en 0,85, o mitad en 0,99 y mitad en 0,6. Son dos situaciones que
    # piden umbrales distintos, y la única manera de distinguirlas es ver
    # cuántos mensajes cayeron en cada tramo.
    st.markdown("**📐 Distribución de la probabilidad**")
    st.caption(
        "Cuántos mensajes detectó el clasificador con cada nivel de confianza, "
        "con los mismos filtros de arriba."
    )

    distribucion, err_dist = fetch(
        "/mensajes/estadisticas/distribucion-probabilidad",
        params=params_idioma or None,
        timeout=30,
    )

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
                df_dist[["etiqueta", "cantidad", "porcentaje", "acumulado_desde"]],
                use_container_width=True,
                hide_index=True,
                column_config={
                    "etiqueta": st.column_config.TextColumn("Tramo de confianza"),
                    "cantidad": st.column_config.NumberColumn("Mensajes", format="%d"),
                    "porcentaje": st.column_config.NumberColumn("%", format="%.1f%%"),
                    "acumulado_desde": st.column_config.NumberColumn(
                        "Acumulado ≥",
                        format="%d",
                        help=(
                            "Mensajes en este tramo y en todos los de más "
                            "confianza: con cuántos te quedás si cortás acá."
                        ),
                    ),
                },
            )
            st.caption(
                f"Total con idioma detectado: {total_dist:,}".replace(",", ".")
                + ". El último tramo incluye el 1,00; «sin confianza guardada» "
                "son filas con idioma pero sin probabilidad (detección vieja) y "
                "por eso no entran en el acumulado."
            )

        with col_graf:
            # Sólo los tramos reales: la barra de "sin confianza guardada" no
            # tiene lugar en un eje que va de 0 a 1, y ponerla al costado la
            # haría parecer el tramo más bajo.
            df_barras = df_dist[df_dist["tramo"] >= 0].sort_values("tramo")
            fig_dist = px.bar(
                df_barras,
                x="etiqueta",
                y="cantidad",
                template=PLOTLY_TEMPLATE,
                color_discrete_sequence=COLOR_SEQUENCE,
            )
            fig_dist.update_layout(
                paper_bgcolor="rgba(0,0,0,0)",
                plot_bgcolor="rgba(0,0,0,0)",
                margin=dict(t=10, b=10, l=10, r=10),
                xaxis_title="Confianza",
                yaxis_title="Mensajes",
            )
            st.plotly_chart(fig_dist, use_container_width=True)
