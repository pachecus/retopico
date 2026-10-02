"""
Página: Explorador de Tópicos.

Para un run de modelo terminado muestra:
- Sus evaluaciones: qué métodos se aplicaron, en qué estado están y su
  resultado global, con un botón para encolar los que faltan.
- La calidad de cada tópico: los `per_topic` de todas las evaluaciones
  cruzados en una tabla, con alertas y un gráfico de coherencia contra lift
  (ver `components/topic_quality.py`).
- El flujo de redes y foros a tópicos (Sankey), que sale de la evaluación
  `source_flow`, filtrable por red y por tópico y coloreable por una métrica.

Nada se calcula acá: todo se lee de `results_ev`.

Evaluar no es sincrónico: la API encola y el orquestador de procesamiento
levanta la evaluación en su próximo ciclo. Por eso el panel se refresca solo.
"""

import math
import os
import sys

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

# Asegurar que components/ esté en el path cuando se corre desde pages/
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from components.api import fetch
from components.sankey import LEVEL_SOURCE, LEVELS, build_sankey
from components.sidebar import render_sidebar
from components.topic_quality import (
    ALERTS, LIFT_RANDOM, METHOD_HINTS, METRICS, NPMI_RANDOM, finished_results,
    metric_colors, metric_summary, topic_hover, topic_rows,
)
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

# Qué columna de la tabla de calidad se marca con cada alerta.
ALERT_COLUMN = {
    "random": "Lift",
    "catchall": "Mejor en otro",
    "incoherent": "NPMI",
    "template": "Cobertura cero",
    "few_words": "Evaluadas",
    "marginal": "% del run",
}
ALERT_CELL_STYLE = "background-color: rgba(224,102,102,.25); color: #fca5a5"

# Filtro de tópicos del Sankey.
TOPICS_ALL, TOPICS_ALERT, TOPICS_OK, TOPICS_PICK = "all", "alert", "ok", "pick"
TOPIC_FILTERS = {
    TOPICS_ALL: "Todos",
    TOPICS_ALERT: "Con alguna alerta",
    TOPICS_OK: "Sin alertas",
    TOPICS_PICK: "Elegir…",
}
NO_COLOR = "none"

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


def _summary(name_em: str, results: dict | None) -> str:
    """Una línea con el resultado global, para la tabla del panel. Con la
    escala al lado: un 0,06 de NPMI y un 2,4 de lift no se leen igual."""
    if not results:
        return "—"
    if "error" in results:
        return f"❌ {results['error']}"
    summary = results.get("global", {})
    if "value" in summary:
        hint = METHOD_HINTS.get(name_em)
        return f"**{summary['value']}**" + (f"  \n<small>{hint}</small>" if hint else "")
    if "messages" in summary:
        return f"{summary['messages']:,} mensajes"
    return str(summary)[:80]


def _topic_name(row: dict, words: int = 3) -> str:
    return f"T{row['number']} · {', '.join(row['words'][:words])}"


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
        c_result.markdown(_summary(m["name_em"], ev["results_ev"] if ev else None),
                          unsafe_allow_html=True)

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


evaluations, err = fetch(f"/runs/{id_r}/evaluations")
if err:
    st.error(err)
    st.stop()

rows = topic_rows(finished_results(evaluations))
rows_by_id = {r["id_dt"]: r for r in rows}


# ── Calidad por tópico ────────────────────────────────────────────────────────
st.subheader("🩺 Calidad por tópico")


def _quality_table(rows: list[dict]):
    """La tabla de calidad, peores primero, con las celdas que disparan una
    alerta marcadas en rojo."""
    ordered = sorted(rows, key=lambda r: (
        -len(r["alerts"]),
        r["npmi"] if r["npmi"] is not None else float("inf"),
    ))
    table = pd.DataFrame([{
        "Tópico": f"T{r['number']}",
        "Palabras": ", ".join(r["words"]),
        "Alertas": ", ".join(ALERTS[a][0] for a in r["alerts"]),
        "Mensajes": r["messages"],
        "% del run": r["share"],
        "NPMI": r["npmi"],
        "C_V": r["cv"],
        "Lift": r["lift"],
        "Mejor en otro": r["better_elsewhere"],
        "Cobertura cero": r["zero_coverage"],
        "Propias": r["exclusive_words"],
        "Evaluadas": r["words_evaluated"],
        "Reparto entre redes": r["source_entropy"],
    } for r in ordered])
    alerts = [r["alerts"] for r in ordered]

    def highlight(row):
        flagged = {ALERT_COLUMN[a] for a in alerts[row.name]}
        return [ALERT_CELL_STYLE if col in flagged else "" for col in row.index]

    return table.style.apply(highlight, axis=1).format({
        "Mensajes": "{:,.0f}",
        "% del run": "{:.1f}",
        "NPMI": "{:.3f}",
        "C_V": "{:.3f}",
        "Lift": "{:.2f}",
        "Mejor en otro": "{:.0%}",
        "Cobertura cero": "{:.0%}",
        "Propias": "{:.0f}",
        "Evaluadas": "{:.0f}",
        "Reparto entre redes": "{:.2f}",
    }, na_rep="—")


def _quality_scatter(rows: list[dict]) -> go.Figure | None:
    """NPMI contra lift, un punto por tópico. Lift en escala logarítmica: los
    tópicos de emojis llegan a 40 y aplastarían al resto contra el piso."""
    points = [r for r in rows if r["npmi"] is not None and r["lift"]]
    if not points:
        return None
    df = pd.DataFrame([{
        "Tópico": _topic_name(r, words=5),
        "T": f"T{r['number']}",
        "NPMI": r["npmi"],
        "Lift": r["lift"],
        "Mensajes": r["messages"] or 0,
        "Reparto entre redes": r["source_entropy"],
        "Alertas": ", ".join(ALERTS[a][0] for a in r["alerts"]) or "—",
    } for r in points])
    has_entropy = df["Reparto entre redes"].notna().any()
    fig = px.scatter(
        df, x="NPMI", y="Lift", size="Mensajes", text="T",
        color="Reparto entre redes" if has_entropy else None,
        color_continuous_scale="Viridis", range_color=(0, 1),
        hover_name="Tópico",
        hover_data={"T": False, "NPMI": ":.3f", "Lift": ":.2f", "Mensajes": ":,",
                    "Reparto entre redes": ":.2f", "Alertas": True},
        log_y=True, size_max=40, template=PLOTLY_TEMPLATE,
    )
    fig.update_traces(textposition="top center", textfont_size=10)
    fig.add_hline(y=LIFT_RANDOM, line_dash="dot", line_color="#94a3b8")
    # La etiqueta va aparte: con eje logarítmico, la de `add_hline` toma la y
    # como exponente y queda en 10 en vez de en 1. Las anotaciones van en log10.
    fig.add_annotation(x=1, xref="paper", xanchor="right", y=math.log10(LIFT_RANDOM),
                       yanchor="top", text="lift = azar", showarrow=False,
                       font=dict(color="#94a3b8"))
    fig.add_vline(x=NPMI_RANDOM, line_dash="dot", line_color="#94a3b8",
                  annotation_text="NPMI = azar", annotation_position="top left")
    fig.update_layout(height=520, margin=dict(l=10, r=10, t=30, b=10),
                      paper_bgcolor="rgba(0,0,0,0)")
    return fig


if not rows:
    st.info(
        "Esta sección cruza el resultado por tópico de las evaluaciones. "
        "Calculá al menos una en el panel de arriba y aparece acá cuando termine.",
        icon="⏳",
    )
else:
    cols = st.columns(4)
    for col, key in zip(cols, ("npmi", "cv", "lift")):
        label = METRICS[key][0]
        summary = metric_summary(rows, key)
        if summary is None:
            col.metric(label, "—", help="Método sin calcular.")
            continue
        col.metric(f"{label} · mediana", f"{summary['median']:.3f}")
        weighted = "—" if summary["weighted"] is None else f"{summary['weighted']:.3f}"
        col.caption(f"media {summary['mean']:.3f} · ponderada por mensajes {weighted}")
    with_alerts = sum(1 for r in rows if r["alerts"])
    cols[3].metric("Tópicos con alguna alerta", f"{with_alerts} de {len(rows)}")

    st.dataframe(
        _quality_table(rows),
        hide_index=True,
        use_container_width=True,
        column_config={
            "Palabras": st.column_config.Column(width="medium"),
            "Alertas": st.column_config.Column(width="medium"),
            "NPMI": st.column_config.Column(
                help="Si sus palabras top aparecen juntas en los mensajes. De -1 a 1; 0 = azar."),
            "C_V": st.column_config.Column(
                help="Otra medida de coherencia (Röder et al., 2015), de 0 a 1."),
            "Lift": st.column_config.Column(
                help="Cuánto usan sus mensajes sus palabras top, contra un mensaje al azar. 1 = azar."),
            "Mejor en otro": st.column_config.Column(
                help="Fracción de sus mensajes que las palabras de otro tópico cubrirían mejor."),
            "Cobertura cero": st.column_config.Column(
                help="Fracción de sus mensajes que no usa ninguna de sus palabras top."),
            "Propias": st.column_config.Column(
                help="Palabras de su top que no están en el top de ningún otro tópico."),
            "Evaluadas": st.column_config.Column(
                help="Palabras que entraron en la medida. Menos de 10: el nombre se cortó en 100 caracteres."),
            "Reparto entre redes": st.column_config.Column(
                help="0 si todos sus mensajes vienen de una sola red, 1 si se reparten parejo."),
        },
    )
    with st.expander("¿Qué marca cada alerta?"):
        st.markdown("\n".join(f"- **{label}**: {why}" for label, why in ALERTS.values()))
        st.caption(
            "Los umbrales son fijos y salen de los primeros runs de BTM: sirven para "
            "saber qué tópicos mirar primero, no para descartarlos solos. Están en "
            "`frontend/components/topic_quality.py`."
        )

    fig = _quality_scatter(rows)
    if fig is not None:
        st.markdown("**Coherencia contra lift**")
        st.plotly_chart(fig, use_container_width=True)
        st.caption(
            "Arriba a la derecha, tópicos sanos. **NPMI alta y lift bajo**: las palabras "
            "tienen sentido pero el tópico junta mensajes que no las usan (cajón de "
            "sastre). **NPMI baja y lift alto**: pocas palabras que se repiten mucho "
            "(fórmulas, spam). Abajo a la izquierda, candidatos a descartar o fusionar. "
            "El tamaño es la cantidad de mensajes."
        )

st.divider()


# ── Sankey ────────────────────────────────────────────────────────────────────
st.subheader("🔀 Flujo de redes y foros a tópicos")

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
networks = results["detail"]["sources"]
network_ids = sorted(networks, key=int)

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

c_topics, c_networks, c_color = st.columns([2, 2, 1.5])
topic_filter = c_topics.radio(
    "Tópicos",
    options=list(TOPIC_FILTERS),
    format_func=TOPIC_FILTERS.get,
    horizontal=True,
    key="topicos_filtro",
)
# Las claves llevan el run: cada run tiene sus redes y sus tópicos, y una
# selección vieja con opciones que ya no existen rompería el widget.
picked_networks = c_networks.multiselect(
    "Redes",
    options=network_ids,
    default=network_ids,
    format_func=networks.get,
    key=f"topicos_redes_{id_r}",
)
color_by = c_color.selectbox(
    "Colorear tópicos por",
    options=[NO_COLOR, *METRICS],
    format_func=lambda k: "Nada" if k == NO_COLOR else METRICS[k][0],
    key="topicos_color",
)

topics = None
if topic_filter == TOPICS_ALERT:
    topics = {r["id_dt"] for r in rows if r["alerts"]}
elif topic_filter == TOPICS_OK:
    topics = {r["id_dt"] for r in rows if not r["alerts"]}
elif topic_filter == TOPICS_PICK:
    topics = set(st.multiselect(
        "Tópicos a mostrar",
        options=[r["id_dt"] for r in rows],
        format_func=lambda i: _topic_name(rows_by_id[i]),
        key=f"topicos_elegidos_{id_r}",
    ))
filtered_networks = len(picked_networks) < len(network_ids)

sankey = build_sankey(
    results, level, top_forums,
    topics=topics,
    networks=set(picked_networks) if filtered_networks else None,
    topic_colors=metric_colors(rows, color_by) if color_by != NO_COLOR else None,
    topic_extra_hover={r["id_dt"]: topic_hover(r) for r in rows},
)
if not sankey["value"]:
    st.info("Con estos filtros no queda ningún flujo para mostrar.", icon="🔍")
    st.stop()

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
notes = [f"{total:,} mensajes del run, cada uno contado una vez en su tópico dominante."]
if topics is not None or filtered_networks:
    notes.append("Con filtros, el % del hover de cada flujo sigue siendo sobre todo lo que "
                 "sale de su origen, no sólo sobre lo visible.")
if color_by != NO_COLOR:
    label, better = METRICS[color_by]
    scale = ("naranja = más bajo, azul = más alto" if better is None
             else "rojo = peor, verde = mejor")
    notes.append(f"Color según el puesto del tópico en {label} ({scale}; gris = sin dato).")
st.caption(" ".join(notes))

st.divider()
st.caption(
    "🚧 Próximamente en esta página: evolución temporal de los tópicos y mensajes "
    "representativos por tópico."
)
