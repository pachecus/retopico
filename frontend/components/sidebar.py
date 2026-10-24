"""
Componente compartido: Sidebar de navegación.

Uso en cualquier página:
    from components.sidebar import render_sidebar
    render_sidebar()
"""

import os
import streamlit as st

API_BASE = os.getenv("API_BASE_URL", "http://api:8404")

# CSS que debe inyectarse una sola vez por página junto al sidebar
SIDEBAR_CSS = """
<style>
/* Ocultar la navegación automática de Streamlit */
[data-testid="stSidebarNav"] { display: none !important; }

/* Fondo del sidebar */
[data-testid="stSidebar"] {
    background: linear-gradient(180deg, #0f172a 0%, #1e293b 100%);
}
[data-testid="stSidebar"] * {
    color: #e2e8f0 !important;
}

/* Links de navegación */
[data-testid="stSidebar"] a {
    text-decoration: none !important;
    color: #cbd5e1 !important;
    font-size: 0.95rem;
}
[data-testid="stSidebar"] a:hover {
    color: #60a5fa !important;
}
</style>
"""


def render_sidebar() -> None:
    """Renderiza la sidebar de navegación compartida."""
    st.markdown(SIDEBAR_CSS, unsafe_allow_html=True)

    with st.sidebar:
        # ── Encabezado ──────────────────────────────────────────────────────
        st.markdown("## **Topic Modeling**")
        st.caption("uy-social-topic-modeling")
        st.page_link("app.py",             label="📊 Dashboard")
        st.divider()

        # ── Navegación ──────────────────────────────────────────────────────
        # El orden sigue el flujo de trabajo, no el número de archivo: la
        # navegación automática de Streamlit está oculta.
        st.markdown("**Gestión de Modelos**")
        st.page_link("pages/Tareas.py",    label="⚙️ Tareas")
        st.page_link("pages/Topicos.py",   label="🖧 Tópicos")
        st.page_link("pages/Comparar.py",  label="📈 Comparar runs")
        st.page_link("pages/Modelos.py",   label="🧠 Modelos")
        st.page_link("pages/Grilla.py",    label="🔢 Grid search")
        st.page_link("pages/Prompts.py",   label="📝 Prompts")
        st.page_link("pages/Pipelines.py", label="🔀 Pipelines")
        st.divider()
        st.markdown("**Gestión de Mensajes**")
        st.page_link("pages/Mensajes.py",  label="💬 Mensajes")
        st.page_link("pages/Scraping.py",  label="🌐 Scraping")
        st.page_link("pages/Snapshots.py", label="💾 Snapshots")
        st.divider()

        # ── Info ─────────────────────────────────────────────────────────────
        st.caption("API Documentation")
        st.markdown(f"🔗 `{API_BASE}/redoc`")
        st.markdown(f"🔗 `{API_BASE}/docs`")