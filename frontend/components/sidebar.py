"""
Componente compartido: Sidebar de navegación.

Uso en cualquier página:
    from components.sidebar import render_sidebar
    render_sidebar()

La navegación automática de Streamlit se oculta en `.streamlit/config.toml`
(`client.showSidebarNavigation`), y los colores salen del tema: acá no hay CSS.
"""

import base64
from functools import cache
from pathlib import Path

import streamlit as st

from components.api import API_PUBLICA
from components.colores import tema
from components.ui import CARGANDO_HTML, MOVIMIENTO_CSS

# El logo: el texto va en trazos dentro del SVG, así no depende de la fuente.
# Cada uno en dos versiones: la tinta de "Tópico" es marfil en el tema oscuro
# y grafito en el claro.
STATIC = Path(__file__).resolve().parent.parent / "static"
LOGO = {"dark": str(STATIC / "retopico_logo.svg"), "light": str(STATIC / "retopico_logo_claro.svg")}
# El animado lo usa la portada (app.py); el sidebar va siempre con el quieto.
LOGO_ANIMADO = {"dark": str(STATIC / "retopico_logo_animado.svg"),
                "light": str(STATIC / "retopico_logo_animado_claro.svg")}
ICONO = str(STATIC / "retopico_icono.svg")


@cache
def _data_uri(path: str) -> str:
    return "data:image/svg+xml;base64," + base64.b64encode(Path(path).read_bytes()).decode()


def logo_por_tema_css(selector: str, logos: dict[str, str]) -> str:
    """CSS que cambia la imagen de `selector` por la del tema apenas se cambia
    el tema desde el menú. Python elige el logo al dibujar la página
    (`logos[tema()]`), pero `st.context.theme` se entera recién en la corrida
    siguiente: hasta entonces se vería el del tema anterior. `--rt-modo` vale
    blanco o negro según el `color-scheme` de .stApp, y una style query lo lee
    (Chrome y Edge; en otro navegador, el logo se corrige al primer clic).
    Con `st.markdown`: `st.html` descarta un `<style>` con `@property`."""
    return (
        "<style>"
        "@property --rt-modo { syntax: '<color>'; inherits: true; initial-value: black; }"
        ".stApp { --rt-modo: light-dark(white, black); }"
        f"@container style(--rt-modo: white) {{ {selector} {{ content: url({_data_uri(logos['light'])}); }} }}"
        f"@container style(--rt-modo: black) {{ {selector} {{ content: url({_data_uri(logos['dark'])}); }} }}"
        "</style>"
    )

# Las páginas, por grupo y en el orden del flujo de trabajo: lanzar corridas,
# ver qué salió, configurar con qué se corre, y los datos. Cada una:
# (archivo, nombre, ícono Material, para qué sirve). El Dashboard arma sus
# accesos rápidos con esta misma lista.
NAV = [
    ("Tareas", [
        ("pages/Tareas.py", "Tareas", "pending_actions", "Encolar corridas y seguir la cola."),
        ("pages/Grilla.py", "Grid search", "grid_on", "Grillas de parámetros para el cluster."),
    ]),
    ("Evaluación", [
        ("pages/Topicos.py", "Tópicos", "hub", "Tópicos de un run y sus evaluaciones."),
        ("pages/Evolucion.py", "Evolución", "timeline", "Cómo cambian los temas de una ventana a otra."),
    ]),
    ("Modelo", [
        ("pages/Modelos.py", "Modelos", "model_training", "Algoritmos e instancias."),
        ("pages/Pipelines.py", "Pipelines", "account_tree", "Recetas de preprocesamiento y sandbox."),
        ("pages/Prompts.py", "Prompts", "edit_note", "Consignas y estrategias del modelo LLM."),
    ]),
    ("Mensajes", [
        ("pages/Mensajes.py", "Mensajes", "forum", "Resumen del corpus, muestreo y estadísticas."),
        ("pages/Scraping.py", "Scraping", "travel_explore", "Qué se scrapea, cuándo y cómo salió."),
        ("pages/Snapshots.py", "Snapshots", "inventory_2", "Cortes reproducibles del corpus."),
    ]),
]


def render_sidebar() -> None:
    """Renderiza la sidebar de navegación compartida."""
    st.logo(LOGO[tema()], size="large", icon_image=ICONO)
    st.html(CARGANDO_HTML)
    # Las animaciones de las tarjetas y estados, en todas las páginas.
    st.html(MOVIMIENTO_CSS)
    with st.sidebar:
        st.caption("De qué se habla en las redes uruguayas")
        st.page_link("app.py", label="Inicio", icon=":material/home:")
        st.page_link("pages/Dashboard.py", label="Dashboard", icon=":material/space_dashboard:")

        for section, pages in NAV:
            st.caption(section)
            for page, label, icon, _ in pages:
                st.page_link(page, label=label, icon=f":material/{icon}:")

        # La API vista desde el navegador: `api:8404` sólo resuelve adentro de Docker.
        st.caption("API")
        st.page_link(f"{API_PUBLICA}/docs",  label="Swagger", icon=":material/open_in_new:")
        st.page_link(f"{API_PUBLICA}/redoc", label="ReDoc",   icon=":material/open_in_new:")

        # Al final del sidebar: el bloque de un <style> deja un espacio vacío.
        st.markdown(logo_por_tema_css('[data-testid="stSidebarLogo"]', LOGO), unsafe_allow_html=True)
