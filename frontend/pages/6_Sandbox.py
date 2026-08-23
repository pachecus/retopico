"""
Página: Sandbox — Muestreador y Comparador de Mensajes.

Vista split-screen:
- Izquierda (Antes): mensaje original (`messages.message_m`).
- Centro: indicador visual de los pasos del pipeline que atravesó el mensaje.
- Derecha (Después): texto resultante (`message_versions.clean_message_mv`)
  para el `id_pp` elegido.

Solo se puede comparar contra pipelines que ya tengan mensajes procesados
(`message_versions` con ese `id_pp`); si un pipeline nunca corrió, el
conteo da 0 y se avisa en vez de dejar muestrear al pedo.

Los datos se leen a través de la API REST (`/preprocessing/*`, `/mensajes/*`,
`/social-media`).
"""

import os
import sys
from datetime import date, timedelta

import pandas as pd
import requests
import streamlit as st

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from components.sidebar import render_sidebar

API_BASE = os.getenv("API_BASE_URL", "http://api:8404")

st.set_page_config(
    page_title="Sandbox — uy-social",
    page_icon="🧪",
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

    .split-col {
        background:#1e293b;
        border:1px solid #334155;
        border-radius:10px;
        padding:.9rem 1rem;
        height:100%;
    }
    .split-col.antes { border-left:3px solid #f87171; }
    .split-col.despues { border-left:3px solid #4ade80; }
    .split-col .titulo { font-weight:700; font-size:.8rem; letter-spacing:.03em; text-transform:uppercase; margin-bottom:.5rem; }
    .split-col.antes .titulo { color:#f87171; }
    .split-col.despues .titulo { color:#4ade80; }
    .split-col .texto { color:#e2e8f0; font-size:.88rem; white-space:pre-wrap; }

    .steps-track { display:flex; flex-direction:column; gap:.4rem; align-items:center; padding-top:.4rem; }
    .steps-track .step-pill {
        background:#334155;
        border:1px solid #3b82f6;
        color:#93c5fd;
        border-radius:999px;
        padding:.15rem .7rem;
        font-size:.72rem;
        font-family:monospace;
        white-space:nowrap;
    }
    .steps-track .connector { color:#3b82f6; font-size:.9rem; }

    .meta-line { color:#64748b; font-size:.75rem; margin-bottom:.5rem; }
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


def cargar_redes_sociales():
    data, err = fetch("/social-media")
    if err or not data:
        return []
    return data


def render_steps_track(pasos: list[dict]):
    """Columna central: lista vertical de pasos, en orden, todos marcados
    como 'atravesados' porque el mensaje ya tiene una versión limpia para
    este pipeline (o no la tendría)."""
    piezas = ["<div class='steps-track'>"]
    for i, paso in enumerate(pasos):
        piezas.append(f"<div class='step-pill'>✓ {paso['order_ps']}. {paso['name_p']} v{paso['version_p']}</div>")
        if i < len(pasos) - 1:
            piezas.append("<div class='connector'>↓</div>")
    piezas.append("</div>")
    st.markdown("".join(piezas), unsafe_allow_html=True)


# ── Contenido ─────────────────────────────────────────────────────────────────
st.title("🧪 Sandbox — Comparador de Mensajes")
st.markdown(
    "Elegí un **pipeline** ya ejecutado y mirá lado a lado el mensaje "
    "**original** y el resultado **limpio**, con los pasos que atravesó en el medio."
)
st.divider()

with st.spinner("Cargando pipelines..."):
    pipelines, err_pp = fetch("/preprocessing/pipelines")
redes_sociales = cargar_redes_sociales()

if err_pp:
    st.error(err_pp)
    st.stop()
if not pipelines:
    st.info("Todavía no hay pipelines registrados.", icon="🧪")
    st.stop()

col_f1, col_f2, col_f3 = st.columns([1.3, 1, 1])

with col_f1:
    nombres_pp = {f"{p['name_pp']} ({p['steps_count']} pasos)": p["id_pp"] for p in pipelines}
    seleccion_pp = st.selectbox("Pipeline", list(nombres_pp.keys()))
    id_pp = nombres_pp[seleccion_pp]

with col_f2:
    hoy = date.today()
    rango_fechas = st.date_input(
        "Rango de fechas (opcional)",
        value=(hoy - timedelta(days=365), hoy),
        help="Filtra por la fecha del mensaje original.",
    )

with col_f3:
    if redes_sociales:
        opciones_sm = ["Todas"] + [rs["name_sm"] for rs in redes_sociales]
        red_social_sel = st.selectbox("Red social (opcional)", opciones_sm)
    else:
        red_social_sel = "Todas"

fecha_inicio = fecha_fin = None
if isinstance(rango_fechas, tuple) and len(rango_fechas) == 2:
    fecha_inicio, fecha_fin = rango_fechas
elif isinstance(rango_fechas, date):
    fecha_inicio = fecha_fin = rango_fechas

id_sm = None
if red_social_sel != "Todas" and redes_sociales:
    id_sm = next((rs["id_sm"] for rs in redes_sociales if rs["name_sm"] == red_social_sel), None)

# Detalle del pipeline elegido (para la pista central de pasos)
with st.spinner("Cargando pasos del pipeline..."):
    detalle_pp, err_detalle = fetch(f"/preprocessing/pipelines/{id_pp}")
if err_detalle:
    st.error(err_detalle)
    st.stop()
pasos_pipeline = detalle_pp["pasos"]

if fecha_inicio and fecha_fin and fecha_inicio > fecha_fin:
    st.error("La fecha de inicio no puede ser posterior a la fecha de fin.")
    st.stop()

params_conteo = {"id_pp": id_pp}
if fecha_inicio:
    params_conteo["fecha_inicio"] = fecha_inicio.isoformat()
if fecha_fin:
    params_conteo["fecha_fin"] = fecha_fin.isoformat()
if id_sm is not None:
    params_conteo["id_sm"] = id_sm

with st.spinner("Calculando mensajes procesados disponibles..."):
    conteo, err_conteo = fetch("/preprocessing/sandbox/conteo", params=params_conteo, timeout=30)

if err_conteo:
    st.warning(f"No se pudo calcular cuántos mensajes hay disponibles: {err_conteo}")
    cantidad_disponible = None
else:
    cantidad_disponible = conteo["cantidad"]
    if cantidad_disponible == 0:
        st.info(
            "Este pipeline todavía no tiene mensajes procesados que cumplan el filtro "
            "(no hay filas en `message_versions` para este `id_pp`). Probá con otro "
            "pipeline, otra red social o un rango de fechas más amplio.",
            icon="🔎",
        )
    else:
        st.metric("🧪 Mensajes procesados disponibles", f"{cantidad_disponible:,}".replace(",", "."))

with st.form("form_sandbox"):
    tope = min(30, cantidad_disponible) if cantidad_disponible else 30
    tope = max(tope, 3)
    valor_default = min(5, tope)

    cantidad = st.slider("Cantidad a comparar", min_value=1, max_value=tope, value=valor_default)
    submitted = st.form_submit_button(
        "🎲 Muestrear y comparar",
        use_container_width=True,
        disabled=bool(cantidad_disponible == 0 or cantidad_disponible is None),
    )

if submitted:
    params = dict(params_conteo)
    params["cantidad"] = cantidad
    with st.spinner("Muestreando mensajes..."):
        resultados, err = fetch("/preprocessing/sandbox/muestreo", params=params, timeout=45)

    if err:
        st.error(err)
    elif not resultados:
        st.info("No se encontraron mensajes procesados que cumplan ese filtro.", icon="🔎")
    else:
        st.session_state["sandbox_resultados"] = resultados
        st.session_state["sandbox_pasos"] = pasos_pipeline
        st.session_state["sandbox_pipeline_nombre"] = detalle_pp["name_pp"]

resultados = st.session_state.get("sandbox_resultados")
if resultados:
    st.divider()
    st.subheader(f"Comparación — pipeline «{st.session_state.get('sandbox_pipeline_nombre', '')}»")

    pasos_guardados = st.session_state.get("sandbox_pasos", [])

    for m in resultados:
        st.markdown(
            f"<div class='meta-line'>#{m['id_m']} &nbsp;|&nbsp; {m['red_social']} › {m['foro']} › {m['thread']} "
            f"&nbsp;|&nbsp; {m['fecha']} &nbsp;|&nbsp; procesado {m['fecha_procesado']}</div>",
            unsafe_allow_html=True,
        )
        col_antes, col_centro, col_despues = st.columns([2, 1, 2])

        with col_antes:
            st.markdown(
                f"<div class='split-col antes'><div class='titulo'>Antes</div>"
                f"<div class='texto'>{m['mensaje_original']}</div></div>",
                unsafe_allow_html=True,
            )
        with col_centro:
            if pasos_guardados:
                render_steps_track(pasos_guardados)
            else:
                st.caption("Sin pasos configurados.")
        with col_despues:
            texto_limpio = m.get("mensaje_limpio") or "*(sin texto limpio registrado)*"
            st.markdown(
                f"<div class='split-col despues'><div class='titulo'>Después</div>"
                f"<div class='texto'>{texto_limpio}</div></div>",
                unsafe_allow_html=True,
            )
        st.write("")  # separación entre mensajes

    df = pd.DataFrame(resultados)
    csv = df.to_csv(index=False).encode("utf-8")
    st.download_button(
        "⬇️ Descargar comparación (CSV)",
        data=csv,
        file_name="sandbox_comparacion_mensajes.csv",
        mime="text/csv",
    )