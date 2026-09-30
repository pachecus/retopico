"""
Página: Explorador de Tópicos.

Para un run de modelo terminado muestra:
- Sus evaluaciones: qué métodos se aplicaron, en qué estado están y su
  resultado global, con un botón para encolar los que faltan.
- El flujo de redes y foros a tópicos (Sankey), que sale de la evaluación
  `source_flow`. No se calcula acá: se lee de `results_ev`.

Evaluar no es sincrónico: la API encola y el orquestador de procesamiento
levanta la evaluación en su próximo ciclo. Por eso el panel se refresca solo.
"""

import os
import sys

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

# Asegurar que components/ esté en el path cuando se corre desde pages/
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from components.api import fetch
from components.sankey import (
    LEVEL_SOURCE, LEVELS, build_sankey, topic_numbers,
)
from components.sidebar import render_sidebar
from components.ui import CSS_COMUN, ESTADOS_REACTIVABLES, badge_estado

st.set_page_config(
    page_title="Tópicos — uy-social",
    page_icon="🧠",
    layout="wide",
    initial_sidebar_state="expanded",
)

REFRESH_EVALUATIONS = "5s"
PLOTLY_TEMPLATE = "plotly_dark"

# El método de la tabla `evaluation_method` que alimenta el Sankey.
SANKEY_METHOD = "source_flow"

# Foros que se muestran por defecto antes de agrupar el resto en "Otros".
DEFAULT_TOP_FORUMS = 10

st.markdown(CSS_COMUN, unsafe_allow_html=True)
render_sidebar()

st.title("🧠 Explorador de Tópicos")
st.markdown(
    "Elegí un run de modelo para ver sus **evaluaciones** y cómo se reparten sus "
    "tópicos entre **redes sociales y foros**."
)
st.divider()


def _run_label(run: dict) -> str:
    kind = "entrenamiento" if run.get("is_training_r") else "inferencia"
    description = run.get("desc_r") or f"Tarea {run['id_r']}"
    return f"#{run['id_r']} · {run.get('modelo') or '—'} · {kind} · {description}"


def _summary(results: dict | None) -> str:
    """Una línea con el resultado global, para la tabla del panel."""
    if not results:
        return "—"
    if "error" in results:
        return f"❌ {results['error']}"
    summary = results.get("global", {})
    if "value" in summary:
        return f"{summary['value']}"
    if "messages" in summary:
        return f"{summary['messages']:,} mensajes"
    return str(summary)[:80]


# ── Run ───────────────────────────────────────────────────────────────────────
runs, err = fetch("/runs")
if err:
    st.error(err)
    st.stop()

model_runs = [r for r in (runs or []) if r["tipo"] == "modelo" and r["status_r"] == "FINISHED"]
if not model_runs:
    st.info("Todavía no hay runs de modelo terminados. Encolá uno desde **⚙️ Tareas**.", icon="📭")
    st.stop()

run_labels = {r["id_r"]: _run_label(r) for r in model_runs}
id_r = st.selectbox(
    "Run",
    options=list(run_labels),
    format_func=lambda i: run_labels.get(i, f"#{i}"),
    key="topicos_run",
)


# ── Evaluaciones ──────────────────────────────────────────────────────────────
st.subheader("📏 Evaluaciones del run")


@st.fragment(run_every=REFRESH_EVALUATIONS)
def evaluations_panel():
    # Se lee de session_state y no de la variable de afuera: cuando el fragment
    # se reejecuta solo, el script de afuera no corre.
    current_run = st.session_state.get("topicos_run")
    methods, err_m = fetch("/evaluation-methods")
    evaluations, err_e = fetch(f"/runs/{current_run}/evaluations")
    if err_m or err_e:
        st.error(err_m or err_e)
        return
    if not methods:
        st.info(
            "El catálogo de métodos está vacío. Ver `backend/lib/evaluation/README.md` "
            "para darlos de alta.",
            icon="📭",
        )
        return

    by_method = {ev["id_em"]: ev for ev in evaluations}
    for m in methods:
        ev = by_method.get(m["id_em"])
        status = ev["status_ev"] if ev else None
        c_name, c_status, c_result, c_action = st.columns([3, 1.2, 4, 1.5])
        c_name.markdown(f"**{m['name_em']}**  \n<small>{m.get('desc_em') or ''}</small>",
                        unsafe_allow_html=True)
        c_status.markdown(badge_estado(status), unsafe_allow_html=True)
        c_result.markdown(_summary(ev["results_ev"] if ev else None))

        # Aplicar dos veces el mismo método no tiene sentido: sólo se ofrece
        # si nunca corrió o si hay que reintentarlo.
        if status is None or status in ESTADOS_REACTIVABLES:
            label = "▶️ Calcular" if status is None else "🔁 Reintentar"
            if c_action.button(label, key=f"eval_{current_run}_{m['id_em']}",
                               use_container_width=True):
                _, err_post = fetch(f"/runs/{current_run}/evaluations", method="POST",
                                    payload={"id_em": m["id_em"]})
                if err_post:
                    st.error(err_post)
                else:
                    st.rerun(scope="fragment")

        if ev and ev.get("results_ev") and status == "FINISHED":
            with st.expander(f"Detalle de {m['name_em']}"):
                st.json(ev["results_ev"], expanded=False)

    # Cuando termina algo que estaba pendiente, el Sankey de abajo (que está
    # fuera del fragment) tiene que enterarse: se reejecuta la página entera.
    pending = {ev["id_em"] for ev in evaluations if ev["status_ev"] in ("READY", "RUNNING")}
    key_pending = f"_pending_{current_run}"
    before = st.session_state.get(key_pending, set())
    st.session_state[key_pending] = pending
    if before - pending:
        st.rerun(scope="app")


evaluations_panel()
st.divider()


# ── Sankey ────────────────────────────────────────────────────────────────────
st.subheader("🔀 Flujo de redes y foros a tópicos")

evaluations, err = fetch(f"/runs/{id_r}/evaluations")
if err:
    st.error(err)
    st.stop()

flow = next((ev for ev in evaluations if ev["name_em"] == SANKEY_METHOD), None)
if flow is None or flow["status_ev"] != "FINISHED" or not flow.get("results_ev"):
    st.info(
        f"El gráfico sale de la evaluación **{SANKEY_METHOD}**. "
        "Calculala en el panel de arriba y aparece acá cuando termine.",
        icon="⏳",
    )
    st.stop()

results = flow["results_ev"]
n_forums = len(results["detail"]["forums"])

c_level, c_top = st.columns([2, 3])
level = c_level.radio(
    "Nivel",
    options=list(LEVELS),
    format_func=LEVELS.get,
    horizontal=True,
    key="topicos_nivel",
)
top_forums = None
if level != LEVEL_SOURCE and n_forums > 1:
    top_forums = c_top.slider(
        "Foros a mostrar (el resto se agrupa en «Otros»)",
        min_value=1,
        max_value=n_forums,
        value=min(DEFAULT_TOP_FORUMS, n_forums),
        key="topicos_top_foros",
    )

sankey = build_sankey(results, level, top_forums)
fig = go.Figure(go.Sankey(
    arrangement="snap",
    node=dict(
        label=sankey["labels"],
        color=sankey["node_colors"],
        customdata=sankey["node_hover"],
        hovertemplate="%{customdata}<br>%{value:,} mensajes<extra></extra>",
        pad=15,
        thickness=18,
        line=dict(color="#0f172a", width=0.5),
    ),
    link=dict(
        source=sankey["source"],
        target=sankey["target"],
        value=sankey["value"],
        color=sankey["link_colors"],
        customdata=sankey["link_hover"],
        hovertemplate="%{customdata}<extra></extra>",
    ),
))
# Alto según la cantidad de nodos: con 20 tópicos a 600px las etiquetas se pisan.
fig.update_layout(
    template=PLOTLY_TEMPLATE,
    height=max(600, 28 * len(sankey["labels"])),
    font_size=12,
    margin=dict(l=10, r=10, t=10, b=10),
    paper_bgcolor="rgba(0,0,0,0)",
)
st.plotly_chart(fig, use_container_width=True)

total = results["global"]["messages"]
st.caption(f"{total:,} mensajes del run, cada uno contado una vez en su tópico dominante.")

with st.expander("📋 Tópicos del run"):
    numbers = topic_numbers(results["per_topic"])
    rows = []
    for id_dt, topic in results["per_topic"].items():
        rows.append({
            "Tópico": f"T{numbers[id_dt]}",
            "Palabras": ", ".join(topic["words"]),
            "Mensajes": topic["messages"],
            "% del run": round(100 * topic["messages"] / total, 1) if total else 0,
            "Reparto entre redes": topic.get("source_entropy"),
        })
    table = pd.DataFrame(rows).sort_values("Mensajes", ascending=False)
    st.dataframe(table, hide_index=True, use_container_width=True)
    st.caption(
        "**Reparto entre redes**: 0 si todos los mensajes del tópico vienen de una "
        "sola red, 1 si se reparten parejo entre todas."
    )

st.divider()
st.caption(
    "🚧 Próximamente en esta página: evolución temporal de los tópicos y mensajes "
    "representativos por tópico."
)
