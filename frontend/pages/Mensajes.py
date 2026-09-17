"""
Página: Explorador de Mensajes.

Permite navegar el corpus de mensajes almacenados en la base de datos:
- Muestreo aleatorio filtrado por fecha y red social, para tener una
  visión general rápida del contenido.
- Estadísticas del corpus (mensajes por año, mensajes por red social).

Los datos se leen a través de la API REST (`/mensajes/*`, `/social-media`).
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
from components.sidebar import render_sidebar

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


def cargar_snapshots():
    """Catálogo de snapshots para el combobox de filtro opcional."""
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
    se pasa el dict directo).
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
snapshots = cargar_snapshots()

tab_muestreo, tab_stats = st.tabs(["🎲 Muestreo", "📊 Estadísticas"])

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

    with col_f3:
        if snapshots:
            opciones_ss = ["Ninguno"] + [snap["name_ss"] for snap in snapshots]
            snapshot_sel = st.selectbox(
                "Snapshot (opcional)",
                opciones_ss,
                help="Acota el universo a los mensajes que existían al momento de ese snapshot.",
            )
        else:
            st.caption("ℹ️ No hay snapshots fijados todavía.")
            snapshot_sel = "Ninguno"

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

    id_ss = None
    if snapshot_sel != "Ninguno" and snapshots:
        id_ss = next(
            (snap["id_ss"] for snap in snapshots if snap["name_ss"] == snapshot_sel),
            None,
        )

    if fecha_inicio and fecha_fin and fecha_inicio > fecha_fin:
        st.error("La fecha de inicio no puede ser posterior a la fecha de fin.")
        cantidad_disponible = 0
    else:
        params_conteo = {}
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
        params = {"cantidad": cantidad}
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

        c1, c2, c3 = st.columns(3)
        c1.metric("💬 Mensajes en la muestra", len(df))
        if not df.empty:
            c2.metric("🏛️ Foros representados", df["foro"].nunique())
            c3.metric("🗂️ Threads representados", df["thread"].nunique())

        st.caption("Vista general (tabla) — expandí un mensaje para ver el texto completo.")
        st.dataframe(
            df[["id_m", "red_social", "foro", "thread", "fecha", "mensaje"]],
            use_container_width=True,
            hide_index=True,
            column_config={
                "mensaje": st.column_config.TextColumn("mensaje", width="large"),
            },
        )

        with st.expander("📄 Ver mensajes en detalle (tarjetas)"):
            for m in resultados:
                st.markdown(
                    f"""
                    <div class='mensaje-card'>
                        <div class='meta'>
                            #{m['id_m']} &nbsp;|&nbsp; {escape(str(m['red_social']))} &nbsp;›&nbsp;
                            {escape(str(m['foro']))} &nbsp;›&nbsp; {escape(str(m['thread']))} &nbsp;|&nbsp; {escape(str(m['fecha']))}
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
                params_exportacion = {}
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