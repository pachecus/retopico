"""
Componente compartido: Sidebar de navegación.

Uso en cualquier página:
    from components.sidebar import render_sidebar
    render_sidebar()

La navegación automática de Streamlit se oculta en `.streamlit/config.toml`
(`client.showSidebarNavigation`), y los colores salen del tema: acá no hay CSS.
"""

import time
from pathlib import Path

import streamlit as st

from components.api import API_PUBLICA
from components.ui import CARGANDO_HTML, MOVIMIENTO_CSS

# El logo: el texto va en trazos dentro del SVG, así no depende de la fuente.
STATIC = Path(__file__).resolve().parent.parent / "static"
LOGO = str(STATIC / "retopico_logo.svg")
LOGO_ANIMADO = str(STATIC / "retopico_logo_animado.svg")
ICONO = str(STATIC / "retopico_icono.svg")
# Lo que dura la animación de entrada (static/retopico_logo_animado.svg), con margen.
LOGO_ANIMATION_SECS = 3


def render_sidebar() -> None:
    """Renderiza la sidebar de navegación compartida."""
    # La animación del logo corre una vez por sesión, al entrar a la app: al
    # cambiar de página el sidebar se redibuja y, con el animado, volvería a
    # correr cada vez. Se mira el tiempo y no "la primera corrida" porque una
    # página puede correr dos veces al cargar: mientras dura la animación la
    # imagen no cambia (y no se reinicia); después pasa a la quieta, que es su
    # último cuadro. Recargar el navegador es una sesión nueva.
    start = st.session_state.setdefault("_logo_inicio", time.time())
    animating = time.time() - start < LOGO_ANIMATION_SECS
    st.logo(LOGO_ANIMADO if animating else LOGO, size="large", icon_image=ICONO)
    st.html(CARGANDO_HTML)
    # Las animaciones de las tarjetas y estados, en todas las páginas.
    st.html(MOVIMIENTO_CSS)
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
