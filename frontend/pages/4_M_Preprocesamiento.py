"""
Página: Catálogo de Módulos de Preprocesamiento.

Vista principal: tabla con todos los módulos registrados en `preprocessing`
(name_p, version_p, desc_p, date_p) más la cantidad de pipelines donde
aparece cada uno.

Vista detalle: modal (st.dialog) que muestra los parámetros del módulo
(`params_p`, JSON) de forma legible, como árbol y como tabla clave-valor.

Los datos se leen a través de la API REST (`/preprocessing/modules*`).
"""

import os
import sys

import pandas as pd
import requests
import streamlit as st

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from components.sidebar import render_sidebar

API_BASE = os.getenv("API_BASE_URL", "http://api:8404")

st.set_page_config(
    page_title="Módulos de Preprocesamiento — uy-social",
    page_icon="🧩",
    layout="wide",
    initial_sidebar_state="expanded",
)

PLOTLY_TEMPLATE = "plotly_dark"

# ── Estilos (mismo lenguaje visual que el resto del dashboard) ────────────────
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

    .modulo-card {
        background:#1e293b;
        border:1px solid #334155;
        border-radius:10px;
        padding:.9rem 1.1rem;
        margin-bottom:.6rem;
    }
    .modulo-card .nombre { color:#f1f5f9; font-size:1.05rem; font-weight:700; }
    .modulo-card .version {
        display:inline-block;
        background:#334155;
        color:#93c5fd;
        border-radius:999px;
        padding:.05rem .6rem;
        font-size:.72rem;
        margin-left:.5rem;
        font-weight:600;
    }
    .modulo-card .desc { color:#94a3b8; font-size:.85rem; margin:.35rem 0; }
    .modulo-card .meta { color:#64748b; font-size:.75rem; }

    .param-kv {
        display:flex;
        justify-content:space-between;
        border-bottom:1px solid #334155;
        padding:.35rem 0;
        font-size:.85rem;
    }
    .param-kv .k { color:#93c5fd; font-family:monospace; }
    .param-kv .v { color:#e2e8f0; font-family:monospace; text-align:right; }
    </style>
    """,
    unsafe_allow_html=True,
)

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


def _render_params(params: dict | list | None):
    """Renderiza `params_p` como árbol JSON navegable y, si es un dict plano
    (o casi plano), también como tabla clave-valor más fácil de leer."""
    if params is None:
        st.info("Este módulo no tiene parámetros registrados.", icon="ℹ️")
        return

    st.json(params, expanded=True)

    if isinstance(params, dict) and params:
        st.markdown("**Vista clave-valor**")
        filas_html = ""
        for k, v in params.items():
            v_repr = v if not isinstance(v, (dict, list)) else f"{type(v).__name__} ({len(v)} elementos)"
            filas_html += f"<div class='param-kv'><span class='k'>{k}</span><span class='v'>{v_repr}</span></div>"
        st.markdown(f"<div>{filas_html}</div>", unsafe_allow_html=True)


# Compatibilidad: st.dialog es relativamente nuevo (Streamlit >= 1.31). Si no
# existe en la versión instalada, caemos a un expander en la misma página.
_tiene_dialog = hasattr(st, "dialog")

if _tiene_dialog:

    @st.dialog("Parámetros del módulo", width="large")
    def _mostrar_dialogo_params(modulo: dict):
        st.markdown(
            f"### {modulo['name_p']} "
            f"<span style='color:#93c5fd;font-size:.85rem'>v{modulo['version_p']}</span>",
            unsafe_allow_html=True,
        )
        if modulo.get("desc_p"):
            st.caption(modulo["desc_p"])
        st.divider()
        _render_params(modulo.get("params_p"))


# ── Contenido ─────────────────────────────────────────────────────────────────
st.title("🧩 Catálogo de Módulos de Preprocesamiento")
st.markdown(
    "Los **módulos** son los pasos individuales (tokenizar, quitar stopwords, "
    "normalizar, etc.) que después se combinan en **pipelines**. Elegí uno "
    "para inspeccionar sus parámetros."
)
st.divider()

with st.spinner("Cargando módulos..."):
    modulos, err = fetch("/preprocessing/modules")

if err:
    st.error(err)
    st.stop()

if not modulos:
    st.info("Todavía no hay módulos de preprocesamiento registrados.", icon="🧩")
    st.stop()

df = pd.DataFrame(modulos)

c1, c2 = st.columns(2)
c1.metric("🧩 Módulos registrados", len(df))
c2.metric("🔗 Usados en al menos 1 pipeline", int((df["pipelines_count"] > 0).sum()))

st.divider()

tab_tabla, tab_tarjetas = st.tabs(["📋 Tabla", "🗂️ Tarjetas"])

with tab_tabla:
    st.dataframe(
        df[["name_p", "version_p", "desc_p", "date_p", "pipelines_count"]].rename(
            columns={
                "name_p": "Nombre",
                "version_p": "Versión",
                "desc_p": "Descripción",
                "date_p": "Fecha",
                "pipelines_count": "Pipelines",
            }
        ),
        use_container_width=True,
        hide_index=True,
    )

    st.markdown("**Ver parámetros de un módulo**")
    nombres = {f"{m['name_p']} (v{m['version_p']})": m["id_p"] for m in modulos}
    seleccion = st.selectbox("Módulo", list(nombres.keys()), key="select_modulo_tabla")
    if st.button("🔍 Ver parámetros", key="btn_params_tabla"):
        id_p = nombres[seleccion]
        with st.spinner("Cargando detalle..."):
            detalle, err_det = fetch(f"/preprocessing/modules/{id_p}")
        if err_det:
            st.error(err_det)
        elif _tiene_dialog:
            _mostrar_dialogo_params(detalle)
        else:
            with st.expander(f"Parámetros de {detalle['name_p']} v{detalle['version_p']}", expanded=True):
                if detalle.get("desc_p"):
                    st.caption(detalle["desc_p"])
                _render_params(detalle.get("params_p"))

with tab_tarjetas:
    cols = st.columns(3)
    for i, m in enumerate(modulos):
        with cols[i % 3]:
            st.markdown(
                f"""
                <div class='modulo-card'>
                    <div class='nombre'>{m['name_p']}<span class='version'>v{m['version_p']}</span></div>
                    <div class='desc'>{m.get('desc_p') or 'Sin descripción.'}</div>
                    <div class='meta'>📅 {m.get('date_p') or '—'} &nbsp;|&nbsp; 🔗 usado en {m['pipelines_count']} pipeline(s)</div>
                </div>
                """,
                unsafe_allow_html=True,
            )
            if st.button("Ver parámetros", key=f"btn_card_{m['id_p']}", use_container_width=True):
                with st.spinner("Cargando detalle..."):
                    detalle, err_det = fetch(f"/preprocessing/modules/{m['id_p']}")
                if err_det:
                    st.error(err_det)
                elif _tiene_dialog:
                    _mostrar_dialogo_params(detalle)
                else:
                    st.session_state["modulo_expandido"] = detalle

    if not _tiene_dialog and st.session_state.get("modulo_expandido"):
        detalle = st.session_state["modulo_expandido"]
        st.divider()
        with st.expander(f"Parámetros de {detalle['name_p']} v{detalle['version_p']}", expanded=True):
            if detalle.get("desc_p"):
                st.caption(detalle["desc_p"])
            _render_params(detalle.get("params_p"))