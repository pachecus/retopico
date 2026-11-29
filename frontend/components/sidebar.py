"""
Componente compartido: Sidebar de navegación.

Uso en cualquier página:
    from components.sidebar import render_sidebar
    render_sidebar()

La navegación automática de Streamlit se oculta en `.streamlit/config.toml`
(`client.showSidebarNavigation`), y los colores salen del tema: acá no hay CSS.
"""

import base64
import json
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
# El de la barra cerrada: "RT" con el racimo.
LOGO_CERRADA = {"dark": str(STATIC / "retopico_rt.svg"), "light": str(STATIC / "retopico_rt_claro.svg")}
TRANSICION = STATIC / "retopico_transicion.svg"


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

# La transición del logo al abrir y cerrar la barra: "ReTópico" ↔ "RT". Los logos
# son quietos; esto cambia la imagen por la animada sólo mientras dura, y sólo
# cuando la barra se abre o se cierra (al cambiar de página no corre). Streamlit
# no avisa de eso a Python, así que mira el `data-collapsed` de la barra desde la
# página. Es un solo SVG, en los colores del oscuro: el script le cambia los
# colores para el claro y la dirección para abrir. Va en base64 porque
# `st.html` descarta un <script> que tenga algo con forma de etiqueta adentro.
# Si algo de esto deja de existir en Streamlit, quedan los logos quietos.
_TRANSICION_JS = """<script>
(() => {
  if (window.__rtLogo) return;
  window.__rtLogo = true;
  const SVG = %(svg)s, CLARO = %(claro)s, DURACION = 500;
  const ANCHO_LOGO = 430.1 / 115.2, ANCHO_RT = %(ancho_rt)s / 115.2;

  function imagen(cerrar) {
    let s = atob(SVG);
    if (getComputedStyle(document.querySelector(".stApp")).colorScheme === "light")
      for (const [oscuro, claro] of Object.entries(CLARO)) s = s.replaceAll(oscuro, claro);
    if (!cerrar) s = s.replace("animation-direction:normal", "animation-direction:reverse");
    // El comentario la hace única: con la misma URL, el navegador no la reinicia.
    s += String.fromCharCode(60) + "!--" + Date.now() + "--" + String.fromCharCode(62);
    return 'url("data:image/svg+xml;base64,' + btoa(s) + '")';
  }

  function correr(img, cerrar) {
    const alto = img.getBoundingClientRect().height;
    Object.assign(img.style, {content: imagen(cerrar), objectFit: "cover", objectPosition: "left center",
                              maxWidth: "none"});
    // Cerrada, el ícono se angosta de lo que ocupa el logo a lo que ocupa "RT".
    const ancho = cerrar ? [alto * ANCHO_LOGO, alto * ANCHO_RT] : [alto * ANCHO_LOGO, alto * ANCHO_LOGO];
    const a = img.animate(ancho.map(w => ({width: w + "px"})),
                          {duration: DURACION, easing: "cubic-bezier(.45,.05,.3,1)"});
    a.onfinish = a.oncancel = () => {
      for (const p of ["content", "objectFit", "objectPosition", "maxWidth"]) img.style[p] = "";
    };
  }

  function cuandoAparezca(selector, intentos, hacer) {
    const el = document.querySelector(selector);
    if (el && el.getBoundingClientRect().height > 0) return hacer(el);
    if (intentos > 0) setTimeout(() => cuandoAparezca(selector, intentos - 1, hacer), 16);
  }

  new MutationObserver(cambios => {
    if (matchMedia("(prefers-reduced-motion: reduce)").matches) return;
    for (const c of cambios) {
      if (c.target.dataset.testid !== "stSidebar") continue;
      const cerrar = c.target.getAttribute("data-collapsed") === "true";
      cuandoAparezca(cerrar ? '[data-testid="stHeaderLogo"]' : '[data-testid="stSidebarLogo"]', 40,
                     img => correr(img, cerrar));
    }
  }).observe(document.body, {subtree: true, attributes: true, attributeFilter: ["data-collapsed"]});
})();
</script>"""
# Lo que ocupa "RT" a lo ancho, en el viewBox de retopico_rt.svg.
_ANCHO_RT = 174.7
_CLARO = {"#E9E5DD": "#23201D", "#E0A458": "#B86A1E", "#7FB5E0": "#3B7DB5"}


@cache
def _transicion_html() -> str:
    return _TRANSICION_JS % {"svg": json.dumps(base64.b64encode(TRANSICION.read_bytes().strip()).decode()),
                             "claro": json.dumps(_CLARO), "ancho_rt": _ANCHO_RT}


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
        ("pages/Comparar.py", "Comparar runs", "compare_arrows", "Métricas de varios runs, lado a lado."),
        ("pages/Evolucion.py", "Evolución", "timeline", "Cómo cambian los temas de una ventana a otra."),
    ]),
    ("Modelo", [
        ("pages/Modelos.py", "Modelos", "model_training", "Algoritmos e instancias."),
        ("pages/Pipelines.py", "Pipelines", "account_tree", "Recetas de preprocesamiento y sandbox."),
        ("pages/Prompts.py", "Prompts", "edit_note", "Consignas y estrategias del modelo LLM."),
    ]),
    ("Mensajes", [
        ("pages/Mensajes.py", "Mensajes", "forum", "Resumen del corpus, muestreo y estadísticas."),
        ("pages/Recoleccion.py", "Recolección", "travel_explore", "Qué se recolecta, cuándo y cómo salió."),
        ("pages/Snapshots.py", "Snapshots", "inventory_2", "Cortes reproducibles del corpus."),
    ]),
]


def render_sidebar() -> None:
    """Renderiza la sidebar de navegación compartida."""
    st.logo(LOGO[tema()], size="large", icon_image=LOGO_CERRADA[tema()])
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
        st.markdown(logo_por_tema_css('[data-testid="stSidebarLogo"]', LOGO)
                    + logo_por_tema_css('[data-testid="stHeaderLogo"]', LOGO_CERRADA), unsafe_allow_html=True)
        st.html(_transicion_html(), unsafe_allow_javascript=True)
