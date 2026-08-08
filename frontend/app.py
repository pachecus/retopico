"""
Dashboard principal — uy-social-topic-modeling.

Punto de entrada de la aplicación multi-página.
Muestra un resumen de alto nivel del sistema: salud de la API,
métricas clave del corpus y estado del orquestador.
"""

import os
import sys
import requests
import streamlit as st

# Asegurar que components/ esté en el path (necesario cuando se corre desde pages/)
sys.path.insert(0, os.path.dirname(__file__))
from components.sidebar import render_sidebar

API_BASE = os.getenv("API_BASE_URL", "http://api:8404")

st.set_page_config(
    page_title="uy-social-topic-modeling",
    page_icon="📊",
    layout="wide",
    initial_sidebar_state="expanded",
)

# ── Estilos globales (específicos de esta página) ────────────────────────────
st.markdown(
    """
    <style>
    /* Tarjetas métricas */
    [data-testid="stMetric"] {
        background: #1e293b;
        border-radius: 12px;
        padding: 1rem 1.5rem;
        border: 1px solid #334155;
    }
    [data-testid="stMetricLabel"] { color: #94a3b8 !important; font-size: 0.85rem; }
    [data-testid="stMetricValue"] { color: #f1f5f9 !important; font-size: 2rem; font-weight: 700; }

    /* Títulos */
    h1 { color: #f1f5f9 !important; }
    h2, h3 { color: #cbd5e1 !important; }

    /* Fondo general */
    .stApp { background-color: #0f172a; }
    </style>
    """,
    unsafe_allow_html=True,
)

# ── Sidebar ───────────────────────────────────────────────────────────────────
render_sidebar()


# ── Helper ────────────────────────────────────────────────────────────────────
def fetch(endpoint: str):
    """GET a la API. Devuelve el JSON, o None mostrando el error en pantalla."""
    try:
        r = requests.get(f"{API_BASE}{endpoint}", timeout=10)
        r.raise_for_status()
        return r.json()
    except requests.exceptions.ConnectionError:
        st.error(f"No se puede conectar a la API en `{API_BASE}`.")
    except requests.exceptions.HTTPError as e:
        st.error(f"La API respondió {e.response.status_code} en `{endpoint}`.")
    return None


# ── Encabezado ────────────────────────────────────────────────────────────────
st.title("📊 uy-social-topic-modeling")
st.markdown("*Dashboard general del sistema de topic modeling sobre redes sociales uruguayas.*")
st.divider()

# ── Estado del sistema ────────────────────────────────────────────────────────
col_status, col_spacer = st.columns([2, 3])

with col_status:
    st.subheader("🩺 Estado del sistema")
    salud = fetch("/health")
    if salud:
        if salud.get("status") == "ok":
            st.success("✅ API y base de datos conectadas")
        else:
            st.warning(f"⚠️ API degradada — base: {salud.get('database')}")
            if "error" in salud:
                st.caption(salud["error"])
    else:
        st.error("❌ API no disponible")

st.divider()

# ── Métricas del corpus ───────────────────────────────────────────────────────
st.subheader("📈 Resumen del corpus")

resumen = fetch("/resumen")
if resumen:
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("💬 Mensajes",      f"{resumen.get('messages', 0):,}")
    c2.metric("🗂️ Threads",       f"{resumen.get('thread', 0):,}")
    c3.metric("🏛️ Foros",         f"{resumen.get('forum', 0):,}")
    c4.metric("🧠 Tópicos dinámicos", f"{resumen.get('dynamic_topics', 0):,}")
else:
    st.info("No se pudieron cargar las métricas del corpus.")

st.divider()

# ── Accesos rápidos ───────────────────────────────────────────────────────────
st.subheader("🚀 Accesos rápidos")

q1, q2, q3 = st.columns(3)

with q1:
    st.markdown(
        """
        <div style='background:#1e293b;border-radius:12px;padding:1.2rem;border:1px solid #334155;'>
            <h4 style='color:#60a5fa;margin:0'>📅 Scheduler</h4>
            <p style='color:#94a3b8;font-size:0.85rem;margin:.5rem 0 0'>
                Administrá los jobs del orquestador: fechas, intervalos y estado.
            </p>
        </div>
        """,
        unsafe_allow_html=True,
    )

with q2:
    st.markdown(
        """
        <div style='background:#1e293b;border-radius:12px;padding:1.2rem;border:1px solid #334155;'>
            <h4 style='color:#34d399;margin:0'>💬 Mensajes</h4>
            <p style='color:#94a3b8;font-size:0.85rem;margin:.5rem 0 0'>
                Explorá los mensajes almacenados: buscá por foro, thread o texto.
            </p>
        </div>
        """,
        unsafe_allow_html=True,
    )

with q3:
    st.markdown(
        """
        <div style='background:#1e293b;border-radius:12px;padding:1.2rem;border:1px solid #334155;'>
            <h4 style='color:#f59e0b;margin:0'>🧠 Tópicos</h4>
            <p style='color:#94a3b8;font-size:0.85rem;margin:.5rem 0 0'>
                Visualizá los tópicos generados por el modelo y su evolución temporal.
            </p>
        </div>
        """,
        unsafe_allow_html=True,
    )

st.divider()

# ── Botón de refresco ─────────────────────────────────────────────────────────
if st.button("🔄 Actualizar dashboard"):
    st.rerun()
