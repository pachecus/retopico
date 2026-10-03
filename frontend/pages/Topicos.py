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

Junto a los runs propios se listan los importados de otra base (su ficha, ver
"Compartir un run" en el README de `lib/evaluation`). Se ven igual, porque la
página sólo necesita los `results_ev`, pero son de sólo lectura: no se pueden
reevaluar sin los mensajes del original.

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
from components.api import fetch, fetch_binario, subir_archivo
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


def _imported_label(run: dict) -> str:
    description = run.get("desc_ir") or "sin descripción"
    return (f"📥 {run['author_ir']} · #{run['origin_id_r_ir']} · "
            f"{run.get('model_ir') or '—'} · {description}")


def _evaluations_endpoint(selection: tuple[bool, int]) -> str:
    """De dónde salen las evaluaciones del run elegido. Las dos rutas
    devuelven la misma forma."""
    imported, run_id = selection
    return f"/runs-importados/{run_id}/evaluations" if imported else f"/runs/{run_id}/evaluations"


def share_panel(selection: tuple[bool, int] | None):
    """Exportar la ficha del run propio elegido e importar la de otra persona."""
    with st.expander("🔁 Compartir un run (exportar o importar su ficha)"):
        c_export, c_import = st.columns(2)

        with c_export:
            st.markdown("**Exportar**")
            if selection is None or selection[0]:
                st.caption("Elegí un run propio para exportar su ficha.")
            else:
                id_r = selection[1]
                # Dos pasos, como en Tareas: un botón trae los bytes de la API
                # y recién ahí se puede mostrar el `download_button`.
                if st.button(
                    "📝 Preparar ficha", key=f"prep_ficha_{id_r}", use_container_width=True,
                    help="Con qué se hizo el run y el resultado de sus evaluaciones "
                         "terminadas. No lleva mensajes ni el modelo entrenado.",
                ):
                    data, err = fetch_binario(f"/runs/{id_r}/exportar/ficha")
                    if err:
                        st.error(err)
                        st.session_state.pop(f"ficha_run_{id_r}", None)
                    else:
                        st.session_state[f"ficha_run_{id_r}"] = data

                ficha = st.session_state.get(f"ficha_run_{id_r}")
                if ficha:
                    st.download_button(
                        "⬇️ Descargar ficha",
                        data=ficha,
                        file_name=f"run_{id_r}_ficha.json",
                        mime="application/json",
                        key=f"dl_ficha_{id_r}",
                        use_container_width=True,
                    )

        with c_import:
            st.markdown("**Importar**")
            uploaded = st.file_uploader(
                "Ficha de un run (.json)",
                type="json",
                key="upload_ficha",
                help="El archivo que descarga «Preparar ficha» en la base de otra persona. "
                     "Tu catálogo tiene que tener los mismos métodos de evaluación.",
            )
            if st.button("📥 Importar", key="importar_ficha",
                         disabled=uploaded is None, use_container_width=True):
                result, err = subir_archivo(
                    "/runs-importados", "archivo", uploaded.name, uploaded.getvalue()
                )
                if err:
                    st.error(err)
                else:
                    verb = "importado" if result["creado"] else "actualizado"
                    # Los avisos se muestran después del rerun, que es el que
                    # deja elegido el run nuevo.
                    st.session_state["_topicos_notices"] = [
                        ("success", f"Run de **{result['author_ir']}** {verb}."),
                        *(("warning", notice) for notice in result["avisos"]),
                    ]
                    st.session_state["_topicos_run_next"] = (True, result["id_ir"])
                    st.rerun()


def imported_header(id_ir: int):
    """De quién es el run importado, con qué se hizo y el botón para quitarlo."""
    data, err = fetch(f"/runs-importados/{id_ir}")
    if err:
        st.error(err)
        st.stop()

    c_info, c_delete = st.columns([5, 1])
    origin_date = str(data["origin_date_ir"]).replace("T", " ")
    c_info.info(
        f"Run importado de **{data['author_ir']}**: su run #{data['origin_id_r_ir']} del "
        f"{origin_date}. Es de sólo lectura: sus mensajes no están en esta base, así que "
        "acá no se puede reevaluar.",
        icon="📥",
    )
    if c_delete.button("🗑️ Quitar", key=f"delete_imported_{id_ir}", use_container_width=True,
                       help="Borra esta copia. El original sigue en la base de su autor."):
        st.session_state[f"confirm_delete_imported_{id_ir}"] = True

    # Confirmación en dos pasos, como al borrar una tarea.
    if st.session_state.get(f"confirm_delete_imported_{id_ir}"):
        st.warning("¿Quitar este run importado? Se puede volver a importar desde su archivo.")
        yes_col, no_col, _ = st.columns([1, 1, 4])
        if yes_col.button("Sí, quitar", key=f"delete_imported_yes_{id_ir}", type="primary"):
            st.session_state.pop(f"confirm_delete_imported_{id_ir}", None)
            _, err = fetch(f"/runs-importados/{id_ir}", method="DELETE")
            if err:
                st.error(err)
            else:
                st.rerun()
        if no_col.button("Cancelar", key=f"delete_imported_no_{id_ir}"):
            st.session_state.pop(f"confirm_delete_imported_{id_ir}", None)
            st.rerun()

    with st.expander("🧾 Con qué se hizo"):
        # Tópicos y resultados ya se ven abajo; acá va el resto de la ficha.
        st.json(
            {k: v for k, v in data["ficha_ir"].items() if k not in ("topics", "evaluations")},
            expanded=2,
        )


# ── Run ───────────────────────────────────────────────────────────────────────
runs, err = fetch("/runs")
if err:
    st.error(err)
    st.stop()

# Una base que todavía no corrió la migración de `imported_run` sigue viendo
# sus propios runs.
imported_runs, err_imported = fetch("/runs-importados")
if err_imported:
    st.warning(f"No se pudieron leer los runs importados: {err_imported}")

model_runs = [r for r in (runs or []) if r["tipo"] == "modelo" and r["status_r"] == "FINISHED"]
# La selección es `(importado, id)`: un `id_r` propio y un `id_ir` importado
# pueden coincidir.
run_labels = {(False, r["id_r"]): _run_label(r) for r in model_runs}
run_labels.update({(True, r["id_ir"]): _imported_label(r) for r in imported_runs or []})

# El run recién importado queda elegido. Se aplica acá y no al importar: el
# valor de un widget no se puede tocar después de dibujarlo.
if (pending := st.session_state.pop("_topicos_run_next", None)) in run_labels:
    st.session_state["topicos_run"] = pending
# Una selección que ya no está (un importado que se quitó) rompería el selectbox.
if st.session_state.get("topicos_run") not in run_labels:
    st.session_state.pop("topicos_run", None)

if run_labels:
    selection = st.selectbox(
        "Run",
        options=list(run_labels),
        format_func=run_labels.get,
        key="topicos_run",
    )
else:
    selection = None
    st.info(
        "Todavía no hay runs de modelo terminados. Encolá uno desde **⚙️ Tareas**, "
        "o importá la ficha de un run de otra persona.",
        icon="📭",
    )

for kind, message in st.session_state.pop("_topicos_notices", []):
    getattr(st, kind)(message)
share_panel(selection)
if selection is None:
    st.stop()

imported, run_id = selection
# Para las `key` de los widgets que dependen del run.
run_key = f"imp{run_id}" if imported else str(run_id)
if imported:
    imported_header(run_id)


# ── Evaluaciones ──────────────────────────────────────────────────────────────
st.subheader("📏 Evaluaciones del run")


@st.fragment(run_every=REFRESH_EVALUATIONS)
def evaluations_panel():
    # Se lee de session_state y no de la variable de afuera: cuando el fragment
    # se reejecuta solo, el script de afuera no corre.
    current = st.session_state.get("topicos_run")
    if current is None:
        return
    imported, current_run = current
    methods, err_m = fetch("/evaluation-methods")
    evaluations, err_e = fetch(_evaluations_endpoint(current))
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
        # si nunca corrió o si hay que reintentarlo. Y nunca sobre un run
        # importado: sus mensajes no están en esta base.
        if not imported and (status is None or status in ESTADOS_REACTIVABLES):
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
    key_pending = f"_pending_{current}"
    before = st.session_state.get(key_pending, set())
    st.session_state[key_pending] = pending
    if before - pending:
        st.rerun(scope="app")


evaluations_panel()
st.divider()


evaluations, err = fetch(_evaluations_endpoint(selection))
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
    key=f"topicos_redes_{run_key}",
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
        key=f"topicos_elegidos_{run_key}",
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
