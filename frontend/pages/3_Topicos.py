"""
Página: Explorador de Tópicos.

Visualiza los tópicos dinámicos generados por el modelo (BERTopic u otro)
y permite explorar su evolución temporal.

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
    page_title="Tópicos — uy-social",
    page_icon="🧠",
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
st.title("🧠 Explorador de Tópicos")
st.markdown(
    "Visualizá los **tópicos dinámicos** generados por el modelo de topic modeling, "
    "sus palabras clave representativas y su evolución en el tiempo."
)
st.divider()

st.info(
    "🚧 **Página en construcción.** Esta sección mostrará:\n"
    "- Listado de tópicos detectados con sus palabras clave\n"
    "- Gráfico de evolución temporal de tópicos (Topics over Time)\n"
    "- Mensajes representativos por tópico\n"
    "- Distribución de tópicos por foro/red social",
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
        <div style='font-size:4rem;'>🧠</div>
        <h3 style='color:#f59e0b;margin:.5rem 0'>Explorador de Tópicos</h3>
        <p style='color:#64748b;max-width:480px;margin:0 auto;'>
            Próximamente: visualización de tópicos dinámicos, evolución temporal,
            palabras clave y mensajes representativos por tópico.
        </p>
    </div>
    """,
    unsafe_allow_html=True,
)
