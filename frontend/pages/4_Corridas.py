"""
Página: Corridas.

La tabla `run` es la cola de trabajo del orquestador de procesamiento. Acá se
encolan corridas y se sigue su estado y su log.

Nada de esto es sincrónico: encolar una corrida devuelve enseguida y el
orquestador la levanta en su próximo ciclo. Por eso la vista se refresca sola con
`st.fragment(run_every=...)`, que reejecuta sólo ese pedazo de la página en vez
de recargarla entera.
"""

import os
import sys

import streamlit as st

# Asegurar que components/ esté en el path cuando se corre desde pages/
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from components.api import fetch, fetch_silencioso
from components.sidebar import render_sidebar
from components.ui import CSS_COMUN, badge_estado, render_log

st.set_page_config(
    page_title="Corridas — uy-social",
    page_icon="⚙️",
    layout="wide",
    initial_sidebar_state="expanded",
)

# Cada cuánto se refrescan solos los paneles. La cola cambia poco; un log en
# vivo se mira de cerca y conviene que vaya más rápido.
REFRESCO_COLA = "5s"
REFRESCO_LOG = "3s"

st.markdown(CSS_COMUN, unsafe_allow_html=True)
render_sidebar()

st.title("⚙️ Corridas")
st.markdown(
    "Encolá corridas de **preprocesamiento** o de **modelo** y seguí su estado en vivo. "
    "El orquestador levanta la primera que encuentre en `READY`."
)
st.divider()

tab_cola, tab_nueva = st.tabs(["📋 Cola de corridas", "➕ Encolar corrida"])

# ══════════════════════════════════════════════════════════════════════════════
# TAB 1 — COLA
# ══════════════════════════════════════════════════════════════════════════════
with tab_cola:

    @st.fragment(run_every=REFRESCO_COLA)
    def panel_cola():
        """Se reejecuta solo cada pocos segundos, sin recargar la página."""
        runs, err = fetch("/runs")
        if err:
            st.error(err)
            return
        if not runs:
            st.info(
                "No hay corridas todavía. Usá la pestaña 'Encolar corrida' para crear la primera.",
                icon="📭",
            )
            return

        en_curso = sum(1 for r in runs if r["status_r"] == "RUNNING")
        en_espera = sum(1 for r in runs if r["status_r"] == "READY")
        c1, c2, c3 = st.columns(3)
        c1.metric("Total", len(runs))
        c2.metric("En espera", en_espera)
        c3.metric("Ejecutando", en_curso)

        for run in runs:
            corpus = run.get("snapshot") or "corpus completo"
            modelo = run.get("modelo") or "sin modelo"
            titulo = run.get("desc_r") or f"Corrida {run['id_r']}"
            ejecutada = str(run.get("date_r") or "").replace("T", " ") or "todavía no"
            st.markdown(
                f"""
                <div class='tarjeta'>
                    <h4>{titulo} &nbsp; {badge_estado(run['status_r'])}</h4>
                    <p>
                        <strong>Tipo:</strong> {run['tipo']} &nbsp;|&nbsp;
                        <strong>Pipeline:</strong> {run.get('pipeline') or '—'} &nbsp;|&nbsp;
                        <strong>Modelo:</strong> {modelo} &nbsp;|&nbsp;
                        <strong>Corpus:</strong> {corpus} &nbsp;|&nbsp;
                        <strong>Ejecutada:</strong> {ejecutada}
                    </p>
                </div>
                """,
                unsafe_allow_html=True,
            )

    panel_cola()

    st.divider()
    st.subheader("📄 Log de una corrida")

    # El selector va afuera del fragment: si se reejecutara con él, la selección
    # se perdería cada pocos segundos.
    runs_para_log, _ = fetch("/runs")
    if not runs_para_log:
        st.caption("No hay corridas para inspeccionar.")
    else:
        # Diccionario y no un `next(...)` dentro del format_func: el selectbox
        # recuerda su valor entre reruns, y si esa corrida ya no está en la lista
        # un `next` sin default larga StopIteration y se cae la página entera.
        etiquetas_run = {}
        for r in runs_para_log:
            titulo = r.get("desc_r") or f"Corrida {r['id_r']}"
            etiquetas_run[r["id_r"]] = f"{titulo} — {r['status_r']}"
        elegido = st.selectbox(
            "Corrida",
            options=list(etiquetas_run),
            format_func=lambda i: etiquetas_run.get(i, f"#{i}"),
            key="run_para_log",
        )

        @st.fragment(run_every=REFRESCO_LOG)
        def panel_log():
            datos, err = fetch_silencioso(f"/runs/{elegido}/log")
            if err:
                st.error(err)
                return
            if datos is None:
                st.caption(
                    "La corrida todavía no arrancó: el log aparece cuando el "
                    "orquestador la levanta."
                )
                return
            render_log(datos["lineas"])

        panel_log()

# ══════════════════════════════════════════════════════════════════════════════
# TAB 2 — ENCOLAR
# ══════════════════════════════════════════════════════════════════════════════
with tab_nueva:
    st.subheader("➕ Encolar corrida")

    snapshots = fetch("/snapshots")[0] or []
    pipelines = fetch("/preprocessing-pipelines")[0] or []
    modelos = fetch("/models")[0] or []

    # Todas las etiquetas se arman como diccionarios id -> texto legible. El
    # usuario elige por nombre; el id sólo viaja en el payload.
    etiquetas_pp = {p["id_pp"]: p["name_pp"] for p in pipelines}
    etiquetas_mdl = {m["id_mdl"]: m["name_mdl"] for m in modelos}
    etiquetas_snap = {
        s["id_ss"]: f"{s['name_ss']} ({s['msg_qtty_ss']:,} mensajes)" for s in snapshots
    }

    if not pipelines:
        st.warning(
            "No hay ningún pipeline de preprocesamiento cargado, y una corrida "
            "necesita uno. Hay que crearlo antes de poder encolar.",
            icon="⚠️",
        )

    with st.form("form_nueva_corrida"):
        col_a, col_b = st.columns(2)

        with col_a:
            id_pp = st.selectbox(
                "Pipeline de preprocesamiento",
                options=list(etiquetas_pp),
                format_func=lambda i: etiquetas_pp.get(i, str(i)),
                help="Con qué receta se limpia el texto. Es obligatorio.",
            )
            desc_r = st.text_input(
                "Nombre de la corrida",
                placeholder="ej. BERTopic sobre el corpus 2020-2026",
                help="Es lo que vas a ver en la lista para reconocerla.",
            )

        with col_b:
            id_ss = st.selectbox(
                "Corpus",
                options=[None] + list(etiquetas_snap),
                format_func=lambda i: (
                    "Corpus completo (sin snapshot)"
                    if i is None
                    else etiquetas_snap.get(i, str(i))
                ),
                help="Un snapshot fija el corte del corpus para que la corrida sea reproducible.",
            )
            id_mdl = st.selectbox(
                "Modelo de tópicos",
                options=[None] + list(etiquetas_mdl),
                format_func=lambda i: (
                    "Sin modelo (sólo preprocesamiento)"
                    if i is None
                    else etiquetas_mdl.get(i, str(i))
                ),
                help="Sin modelo, la corrida sólo preprocesa. El tipo de corrida sale de acá.",
            )

        # Las descripciones de lo elegido, para no tener que ir a otra página a
        # recordar qué hace cada pipeline.
        for elegido, catalogo, clave_id, clave_desc in (
            (id_pp, pipelines, "id_pp", "desc_pp"),
            (id_mdl, modelos, "id_mdl", "desc_mdl"),
        ):
            if elegido is not None:
                item = next((x for x in catalogo if x[clave_id] == elegido), None)
                if item and item.get(clave_desc):
                    st.caption(f"ℹ️ {item[clave_desc]}")

        st.caption(
            "El rango de fechas y el resto de la configuración van en los parámetros "
            "de la corrida, que por ahora se dejan vacíos."
        )

        encolar = st.form_submit_button("▶️ Encolar", use_container_width=True)

        if encolar:
            payload = {
                "id_pp": int(id_pp),
                "id_ss": int(id_ss) if id_ss else None,
                "id_mdl": int(id_mdl) if id_mdl else None,
                "desc_r": desc_r or None,
            }
            resultado, err = fetch("/runs", method="POST", payload=payload)
            if err:
                st.error(err)
            else:
                nombre = desc_r or f"Corrida {resultado['id_r']}"
                st.success(
                    f"✅ **{nombre}** quedó encolada. Mirala en la pestaña "
                    "'Cola de corridas': el orquestador la levanta en su próximo ciclo."
                )
