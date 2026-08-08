"""
Página: Explorador de Mensajes.

Permite navegar el corpus de mensajes almacenados en la base de datos:
foros, threads y mensajes individuales.

— EN CONSTRUCCIÓN —
Los componentes se implementarán cuando los endpoints de la API estén disponibles.
"""

import streamlit as st
import os
import sys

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

# ── Estilos específicos de esta página ────────────────────────────────────────────
st.markdown(
    """
    <style>
    .stApp { background-color: #0f172a; }
    h1, h2, h3 { color: #f1f5f9 !important; }
    p, label, span { color: #cbd5e1; }
    </style>
    """,
    unsafe_allow_html=True,
)

# ── Sidebar ───────────────────────────────────────────────────────────────────
render_sidebar()

# ── Contenido ─────────────────────────────────────────────────────────────────
st.title("💬 Explorador de Mensajes")
st.markdown(
    "Navegá los **mensajes** almacenados en la base de datos, filtrá por foro y thread, "
    "y buscá términos específicos en el corpus."
)
st.divider()

st.info(
    "🚧 **Página en construcción.** Esta sección mostrará:\n"
    "- Listado de foros y threads con métricas (cantidad de mensajes, fechas)\n"
    "- Explorador de mensajes con paginación\n"
    "- Buscador de texto libre en el corpus\n"
    "- Comparativa entre mensaje original y versión preprocesada",
    icon="🚧",
)

# ── Placeholder visual ────────────────────────────────────────────────────────
st.markdown(
    """
    <div style='
        background:#1e293b;
        border:2px dashed #334155;
        border-radius:16px;
        padding:4rem 2rem;
        text-align:center;
        margin-top:2rem;
    '>
        <div style='font-size:4rem;'>💬</div>
        <h3 style='color:#60a5fa;margin:.5rem 0'>Explorador de Mensajes</h3>
        <p style='color:#64748b;max-width:480px;margin:0 auto;'>
            Próximamente: filtrado por foros y threads, búsqueda de texto,
            paginación y comparativa de versiones preprocesadas.
        </p>
    </div>
    """,
    unsafe_allow_html=True,
)
