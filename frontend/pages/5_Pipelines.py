"""
Página: Visualizador de Pipelines de Preprocesamiento.

Vista principal: tarjetas con los pipelines disponibles (name_pp, desc_pp)
indicando la cantidad de pasos que contiene cada uno.

Vista detalle: diagrama de flujo horizontal (HTML/CSS) con la secuencia
exacta de módulos ordenada por `order_ps`. Cada nodo muestra name_p y
version_p; los parámetros de cada paso se pueden expandir debajo del
diagrama (st.expander), en el mismo orden.

Los datos se leen a través de la API REST (`/preprocessing/pipelines*`).
"""

import os
import sys

import requests
import streamlit as st

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from components.sidebar import render_sidebar

API_BASE = os.getenv("API_BASE_URL", "http://api:8404")

st.set_page_config(
    page_title="Pipelines — uy-social",
    page_icon="🔀",
    layout="wide",
    initial_sidebar_state="expanded",
)

# ── Estilos ─────────────────────────────────────────────────────────────────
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

    .pipeline-card {
        background:#1e293b;
        border:1px solid #334155;
        border-radius:10px;
        padding:.9rem 1.1rem;
        margin-bottom:.6rem;
    }
    .pipeline-card .nombre { color:#f1f5f9; font-size:1.05rem; font-weight:700; }
    .pipeline-card .desc { color:#94a3b8; font-size:.85rem; margin:.35rem 0; }
    .pipeline-card .badge {
        display:inline-block;
        background:#334155;
        color:#86efac;
        border-radius:999px;
        padding:.05rem .6rem;
        font-size:.72rem;
        font-weight:600;
    }

    /* ── Flujo horizontal ── */
    .flow-wrapper {
        display:flex;
        align-items:stretch;
        overflow-x:auto;
        padding:1.2rem .2rem 1.6rem .2rem;
        gap:0;
    }
    .flow-step {
        min-width:190px;
        max-width:220px;
        background:#1e293b;
        border:1px solid #3b82f6;
        border-radius:12px;
        padding:.8rem .9rem;
        box-shadow:0 0 0 1px rgba(59,130,246,.15);
        flex-shrink:0;
    }
    .flow-step .order-badge {
        display:inline-flex;
        align-items:center;
        justify-content:center;
        width:22px; height:22px;
        border-radius:50%;
        background:#3b82f6;
        color:white;
        font-size:.72rem;
        font-weight:700;
        margin-bottom:.4rem;
    }
    .flow-step .nombre { color:#f1f5f9; font-weight:700; font-size:.92rem; }
    .flow-step .version {
        display:block;
        color:#93c5fd;
        font-size:.72rem;
        font-family:monospace;
        margin-top:.15rem;
    }
    .flow-arrow {
        display:flex;
        align-items:center;
        justify-content:center;
        min-width:36px;
        color:#3b82f6;
        font-size:1.3rem;
        flex-shrink:0;
    }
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


def render_flujo(pasos: list[dict]):
    """Diagrama de flujo horizontal: un nodo por paso, ordenado por
    order_ps, con flechas entre pasos consecutivos."""
    piezas = ["<div class='flow-wrapper'>"]
    for i, paso in enumerate(pasos):
        piezas.append(
            f"""
            <div class='flow-step'>
                <span class='order-badge'>{paso['order_ps']}</span>
                <div class='nombre'>{paso['name_p']}</div>
                <span class='version'>v{paso['version_p']}</span>
            </div>
            """
        )
        if i < len(pasos) - 1:
            piezas.append("<div class='flow-arrow'>➜</div>")
    piezas.append("</div>")
    st.markdown("".join(piezas), unsafe_allow_html=True)


# ── Contenido ─────────────────────────────────────────────────────────────────
st.title("🔀 Visualizador de Pipelines")
st.markdown(
    "Un **pipeline** es una secuencia ordenada de módulos de preprocesamiento. "
    "Elegí uno para ver el flujo completo, paso a paso."
)
st.divider()

with st.spinner("Cargando pipelines..."):
    pipelines, err = fetch("/preprocessing/pipelines")

if err:
    st.error(err)
    st.stop()

if not pipelines:
    st.info("Todavía no hay pipelines registrados.", icon="🔀")
    st.stop()

# ── Tarjetas resumen ────────────────────────────────────────────────────────
cols = st.columns(3)
for i, p in enumerate(pipelines):
    with cols[i % 3]:
        st.markdown(
            f"""
            <div class='pipeline-card'>
                <div class='nombre'>{p['name_pp']}</div>
                <div class='desc'>{p.get('desc_pp') or 'Sin descripción.'}</div>
                <span class='badge'>🔗 {p['steps_count']} paso(s)</span>
            </div>
            """,
            unsafe_allow_html=True,
        )

st.divider()

# ── Detalle / diagrama ──────────────────────────────────────────────────────
st.subheader("🧭 Diagrama de flujo")

nombres = {p["name_pp"]: p["id_pp"] for p in pipelines}
seleccion = st.selectbox("Pipeline a visualizar", list(nombres.keys()))
id_pp = nombres[seleccion]

with st.spinner("Cargando detalle del pipeline..."):
    detalle, err_det = fetch(f"/preprocessing/pipelines/{id_pp}")

if err_det:
    st.error(err_det)
    st.stop()

st.markdown(f"**{detalle['name_pp']}**" + (f" — {detalle['desc_pp']}" if detalle.get("desc_pp") else ""))

pasos = detalle["pasos"]
if not pasos:
    st.info("Este pipeline todavía no tiene pasos configurados.", icon="🧭")
else:
    render_flujo(pasos)

    st.markdown("**Parámetros por paso**")
    st.caption("Expandí cada paso para ver los parámetros del módulo correspondiente.")
    for paso in pasos:
        with st.expander(f"Paso {paso['order_ps']} · {paso['name_p']} (v{paso['version_p']})"):
            if paso.get("params_p") is None:
                st.info("Este módulo no tiene parámetros registrados.", icon="ℹ️")
            else:
                st.json(paso["params_p"], expanded=True)