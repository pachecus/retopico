"""
Dashboard Streamlit — Mensajes por Año y por Red Social
Consume la API REST del servicio db-crud-api.
"""

import os
import requests
import streamlit as st
import plotly.graph_objects as go
import plotly.express as px

# ─────────────────────────────────────────
# Configuración
# ─────────────────────────────────────────
API_BASE = os.getenv("API_BASE_URL", "http://db-crud-api:8000")

st.set_page_config(
    page_title="Dashboard de Mensajes",
    page_icon="📊",
    layout="wide",
)

# ─────────────────────────────────────────
# Helpers
# ─────────────────────────────────────────

def fetch(endpoint: str):
    """GET a la API, devuelve JSON o muestra error."""
    try:
        r = requests.get(f"{API_BASE}{endpoint}", timeout=10)
        r.raise_for_status()
        return r.json()
    except requests.exceptions.ConnectionError:
        st.error(f"❌ No se puede conectar a la API en `{API_BASE}`. ¿Está corriendo el servicio?")
        return None
    except requests.exceptions.HTTPError as e:
        st.error(f"❌ Error HTTP {e.response.status_code} en `{endpoint}`")
        return None


def pie_chart(labels, values, title, hole=0.35):
    fig = go.Figure(
        go.Pie(
            labels=labels,
            values=values,
            hole=hole,
            textinfo="label+percent",
            hovertemplate="%{label}<br>%{value:,} mensajes<br>%{percent}<extra></extra>",
        )
    )
    fig.update_layout(
        title_text=title,
        title_x=0.5,
        showlegend=True,
        margin=dict(t=60, b=20, l=20, r=20),
        height=420,
    )
    return fig


# ─────────────────────────────────────────
# Header
# ─────────────────────────────────────────
st.title("📊 Dashboard de Mensajes")
st.caption(f"Datos servidos por `{API_BASE}`")

# Health check rápido
health = fetch("/health")
if health and health.get("status") == "ok":
    st.success("✅ API conectada", icon="✅")
else:
    st.warning("⚠️ No se pudo verificar el estado de la API")

st.divider()

# ─────────────────────────────────────────
# Resumen general
# ─────────────────────────────────────────
resumen = fetch("/resumen")
if resumen:
    col1, col2, col3, col4 = st.columns(4)
    col1.metric("💬 Mensajes", f"{resumen.get('messages', 0):,}")
    col2.metric("🧵 Threads", f"{resumen.get('thread', 0):,}")
    col3.metric("🏛️ Foros", f"{resumen.get('forum', 0):,}")
    col4.metric("🏷️ Tópicos dinámicos", f"{resumen.get('dynamic_topics', 0):,}")

st.divider()

# ─────────────────────────────────────────
# Gráficos de torta
# ─────────────────────────────────────────
col_izq, col_der = st.columns(2)

# — Torta: mensajes por año —
with col_izq:
    st.subheader("🗓️ Mensajes por Año")
    data_anio = fetch("/stats/mensajes-por-anio")
    if data_anio:
        if len(data_anio) == 0:
            st.info("No hay datos de mensajes en la base todavía.")
        else:
            labels = [str(d["anio"]) for d in data_anio]
            values = [d["cantidad"] for d in data_anio]
            st.plotly_chart(
                pie_chart(labels, values, "Distribución de mensajes por año"),
                use_container_width=True,
            )
            # Tabla debajo del gráfico
            with st.expander("Ver tabla de datos"):
                st.dataframe(
                    {"Año": labels, "Mensajes": values},
                    use_container_width=True,
                )

# — Torta: mensajes por red social —
with col_der:
    st.subheader("📱 Mensajes por Red Social")
    data_sm = fetch("/stats/mensajes-por-red-social")
    if data_sm:
        if len(data_sm) == 0:
            st.info("No hay datos de redes sociales en la base todavía.")
        else:
            labels_sm = [d["red_social"] for d in data_sm]
            values_sm = [d["cantidad"] for d in data_sm]
            st.plotly_chart(
                pie_chart(labels_sm, values_sm, "Distribución de mensajes por red social"),
                use_container_width=True,
            )
            with st.expander("Ver tabla de datos"):
                st.dataframe(
                    {"Red Social": labels_sm, "Mensajes": values_sm},
                    use_container_width=True,
                )

st.divider()

# ─────────────────────────────────────────
# Botón de refresh
# ─────────────────────────────────────────
if st.button("🔄 Actualizar datos"):
    st.cache_data.clear()
    st.rerun()
