"""
Componente compartido: Sidebar de navegación.

Uso en cualquier página:
    from components.sidebar import render_sidebar
    render_sidebar()

La navegación automática de Streamlit se oculta en `.streamlit/config.toml`
(`client.showSidebarNavigation`), y los colores salen del tema: acá no hay CSS.
"""

from pathlib import Path

import streamlit as st

from components.api import API_PUBLICA
from components.ui import CARGANDO_HTML

# El logo: el texto va en trazos dentro del SVG, así no depende de la fuente.
STATIC = Path(__file__).resolve().parent.parent / "static"
LOGO = str(STATIC / "retopico_logo.svg")
ICONO = str(STATIC / "retopico_icono.svg")


def render_sidebar() -> None:
    """Renderiza la sidebar de navegación compartida."""
    st.logo(LOGO, size="large", icon_image=ICONO)
    st.html(CARGANDO_HTML)
    with st.sidebar:
        st.caption("De qué se habla en las redes uruguayas")
        st.page_link("app.py", label="Dashboard", icon=":material/space_dashboard:")

        # El orden sigue el flujo de trabajo, no el número de archivo.
        st.caption("Modelos")
        st.page_link("pages/Tareas.py",    label="Tareas",      icon=":material/pending_actions:")
        st.page_link("pages/Topicos.py",   label="Tópicos",     icon=":material/hub:")
        st.page_link("pages/Modelos.py",   label="Modelos",     icon=":material/model_training:")
        st.page_link("pages/Grilla.py",    label="Grid search", icon=":material/grid_on:")
        st.page_link("pages/Prompts.py",   label="Prompts",     icon=":material/edit_note:")
        st.page_link("pages/Pipelines.py", label="Pipelines",   icon=":material/account_tree:")

        st.caption("Mensajes")
        st.page_link("pages/Mensajes.py",  label="Mensajes",    icon=":material/forum:")
        st.page_link("pages/Scraping.py",  label="Scraping",    icon=":material/travel_explore:")
        st.page_link("pages/Snapshots.py", label="Snapshots",   icon=":material/inventory_2:")

        # La API vista desde el navegador: `api:8404` sólo resuelve adentro de Docker.
        st.caption("API")
        st.page_link(f"{API_PUBLICA}/docs",  label="Swagger", icon=":material/open_in_new:")
        st.page_link(f"{API_PUBLICA}/redoc", label="ReDoc",   icon=":material/open_in_new:")
