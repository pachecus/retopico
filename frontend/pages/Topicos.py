"""
Página: Explorador de Tópicos.

Para un run de modelo terminado muestra, en una pestaña cada cosa:
- Calidad: los números globales del run y sus evaluaciones (qué métodos se
  aplicaron, en qué estado están y su resultado), con un botón para encolar
  los que faltan o recalcular los que ya terminaron.
- Gráficos: coherencia contra lift, y el flujo de redes y foros a tópicos
  (Sankey), que sale de la evaluación `source_flow`, filtrable por red y por
  tópico y coloreable por una métrica.
- Tópicos: los `per_topic` de todas las evaluaciones cruzados en una tabla,
  con alertas, y los pares de tópicos más parecidos (ver
  `components/topic_quality.py`).
- Cómo se hizo: modelo, instancia, snapshot y pipeline del run y del que
  entrenó su instancia, y con qué parámetros corrió cada evaluación.
- Guía de métricas: qué mide cada método y cómo leerlo (ver
  `components/metric_guide.py`).
- Comparar runs: un botón que abre la página de comparación con este run ya
  elegido (ver `pages/Comparar.py`).

Nada se calcula acá: todo se lee de `results_ev` y de la ficha del run.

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
from components.comparison import IMPORTED, OWN, PRESELECT, is_embedding, preselection
from components.metric_guide import FIELDS, GROUPS, GUIDE, INTRO
from components.sankey import LEVEL_SOURCE, LEVELS, build_sankey
from components.sidebar import render_sidebar
from components.sources import cargar_redes, fuentes_de_params, texto_fuentes
from components.topic_quality import (
    ALERTS, LIFT_RANDOM, METHOD_HINTS, METRICS, NPMI_RANDOM, finished_results,
    metric_colors, metric_legend, metric_summary, similar_pairs, topic_hover, topic_rows,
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
    "similar": "Similitud",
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
    if row.get("is_outlier"):
        return f"T{row['number']} · sin tópico"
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


def imported_header(data: dict):
    """De quién es el run importado y el botón para quitarlo."""
    id_ir = data["id_ir"]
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

# La ficha del run: con qué se hizo. Un importado la trae guardada; la de un
# run propio la arma la API, y sólo si tiene alguna evaluación terminada.
if imported:
    imported_data, err = fetch(f"/runs-importados/{run_id}")
    if err:
        st.error(err)
        st.stop()
    imported_header(imported_data)
    ficha, err_ficha = imported_data["ficha_ir"], None
else:
    ficha, err_ficha = fetch(f"/runs/{run_id}/exportar/ficha")

evaluations, err = fetch(_evaluations_endpoint(selection))
if err:
    st.error(err)
    st.stop()

results = finished_results(evaluations)
rows = topic_rows(results, (ficha or {}).get("topics"))

# El grupo de mensajes sin tópico (el -1 de BERTopic) no es un tema: por
# defecto queda afuera de los promedios, del gráfico de calidad y de la tabla.
# El Sankey lo muestra siempre, porque ahí se ve cuántos mensajes le tocaron.
quality_rows = [r for r in rows if not r["is_outlier"]]
if len(quality_rows) < len(rows) and st.checkbox(
    "Incluir el grupo de mensajes sin tópico",
    key=f"topicos_outlier_{run_key}",
    help="Lo suma a la media, la mediana y la media ponderada del resumen, al gráfico "
         "de coherencia contra lift y a la tabla de tópicos, para ver cuánto cambian. "
         "El valor global de cada evaluación no lo cuenta nunca.",
):
    quality_rows = rows


# ── Calidad ───────────────────────────────────────────────────────────────────
def quality_summary(rows: list[dict], results: dict[str, dict]):
    """Los números globales del run: las métricas por tópico resumidas, y la
    diversidad y la similitud, que son del run entero."""
    if not rows:
        st.info(
            "Todavía no hay evaluaciones terminadas para este run. Calculalas acá "
            "abajo y el resumen aparece cuando terminen.",
            icon="⏳",
        )
        return

    cols = st.columns(3)
    for col, key in zip(cols, ("npmi", "cv", "lift")):
        label = METRICS[key][0]
        summary = metric_summary(rows, key)
        if summary is None:
            col.metric(label, "—", help="Método sin calcular.")
            continue
        col.metric(f"{label} · mediana", f"{summary['median']:.3f}")
        weighted = "—" if summary["weighted"] is None else f"{summary['weighted']:.3f}"
        col.caption(f"media {summary['mean']:.3f} · ponderada por mensajes {weighted}")

    cols = st.columns(3)
    diversity = (results.get("topic_diversity") or {}).get("global")
    if diversity is None:
        cols[0].metric("Diversidad de tópicos", "—", help="Método sin calcular.")
    else:
        cols[0].metric("Diversidad de tópicos", f"{diversity['value']:.3f}",
                       help=METHOD_HINTS["topic_diversity"])
        cols[0].caption(f"{diversity['unique_words']} palabras únicas de {diversity['total_words']}")
    similarity = (results.get("topic_similarity") or {}).get("global")
    if similarity is None:
        cols[1].metric("Similitud entre tópicos", "—", help="Método sin calcular.")
    else:
        cols[1].metric("Similitud entre tópicos · promedio", f"{similarity['value']:.3f}",
                       help=METHOD_HINTS["topic_similarity"])
        cols[1].caption(f"con su más parecido {similarity['mean_nearest']:.3f} · "
                        f"el par más parecido {similarity['max']:.3f}")
    with_alerts = sum(1 for r in rows if r["alerts"])
    cols[2].metric("Tópicos con alguna alerta", f"{with_alerts} de {len(rows)}")
    cols[2].caption("Cuáles y por qué, en la pestaña Tópicos.")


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

    # Las ubicaciones del mapa de tópicos no son métricas: se calculan y se miran
    # en Comparar runs. Acá su detalle volcaría cientos de KB de vectores.
    map_variants = [m for m in methods if is_embedding(m["name_em"])]
    methods = [m for m in methods if not is_embedding(m["name_em"])]
    if map_variants:
        st.caption("Las ubicaciones para el mapa de tópicos ("
                   + ", ".join(f"`{m['name_em']}`" for m in map_variants)
                   + ") se calculan desde la pestaña Mapa de 📈 Comparar runs.")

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

        # Se ofrece si nunca corrió, si hay que reintentarlo o si ya terminó
        # (recalcular: cuando cambió el método, el resultado guardado queda
        # viejo). Nunca sobre un run importado: sus mensajes no están en esta
        # base.
        recalculate = status == "FINISHED"
        if not imported and (status is None or status in ESTADOS_REACTIVABLES or recalculate):
            label = ("▶️ Calcular" if status is None
                     else "♻️ Recalcular" if recalculate else "🔁 Reintentar")
            if c_action.button(label, key=f"eval_{current_run}_{m['id_em']}",
                               use_container_width=True,
                               help="Vuelve a correr el método y pisa este resultado."
                               if recalculate else None):
                _, err_post = fetch(f"/runs/{current_run}/evaluations", method="POST",
                                    payload={"id_em": m["id_em"], "force": recalculate})
                if err_post:
                    st.error(err_post)
                else:
                    st.rerun(scope="fragment")

        if ev and ev.get("results_ev") and status == "FINISHED":
            with st.expander(f"Detalle de {m['name_em']}"):
                st.json(ev["results_ev"], expanded=False)

    # Cuando termina algo que estaba pendiente, lo que está fuera del fragment
    # (el resumen de arriba y las otras pestañas) tiene que enterarse: se
    # reejecuta la página entera.
    pending = {ev["id_em"] for ev in evaluations if ev["status_ev"] in ("READY", "RUNNING")}
    key_pending = f"_pending_{current}"
    before = st.session_state.get(key_pending, set())
    st.session_state[key_pending] = pending
    if before - pending:
        st.rerun(scope="app")


# ── Gráficos ──────────────────────────────────────────────────────────────────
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


def scatter_section(rows: list[dict]):
    st.subheader("🎯 Coherencia contra lift")
    fig = _quality_scatter(rows)
    if fig is None:
        st.info(
            "El gráfico cruza las evaluaciones **coherence_npmi** y "
            "**assignment_coverage**. Calculalas en la pestaña Calidad y aparece acá "
            "cuando terminen.",
            icon="⏳",
        )
        return
    st.plotly_chart(fig, use_container_width=True)
    st.caption(
        "Arriba a la derecha, tópicos sanos. **NPMI alta y lift bajo**: las palabras "
        "tienen sentido pero el tópico junta mensajes que no las usan (cajón de "
        "sastre). **NPMI baja y lift alto**: pocas palabras que se repiten mucho "
        "(fórmulas, spam). Abajo a la izquierda, candidatos a descartar o fusionar. "
        "El tamaño es la cantidad de mensajes."
    )


def _color_legend(legend: dict) -> str:
    """La leyenda del color de los tópicos del Sankey: la escala como una
    barra, con el valor de la métrica en cada punta."""
    (start, end), (first, last) = legend["ends"], legend["values"]
    swatch = "display:inline-block;height:10px;border-radius:5px;vertical-align:middle"
    missing = ""
    if legend["missing"]:
        missing = (f'<span style="{swatch};width:10px;background:{legend["missing_color"]}"></span>'
                   f'<span>sin dato ({legend["missing"]})</span>')
    return (
        '<div style="display:flex;flex-wrap:wrap;align-items:center;gap:.5rem;'
        'font-size:.85rem;color:#cbd5e1;margin:.25rem 0 .5rem">'
        f'<span>Color de los tópicos: <b>{legend["label"]}</b></span>'
        f'<span>{start} ({first:.3g})</span>'
        f'<span style="{swatch};width:200px;'
        f'background:linear-gradient(to right, {", ".join(legend["colors"])})"></span>'
        f'<span>{end} ({last:.3g})</span>'
        f'{missing}'
        '<span style="color:#94a3b8">· según el puesto de cada tópico en el ranking, '
        'no su valor</span>'
        '</div>'
    )


def flow_section(evaluations: list[dict], rows: list[dict], run_key: str):
    st.subheader("🔀 Flujo de redes y foros a tópicos")

    flow = next((ev for ev in evaluations if ev["name_em"] == SANKEY_METHOD), None)
    if flow is None or flow["status_ev"] != "FINISHED" or not flow.get("results_ev"):
        st.info(
            f"El gráfico sale de la evaluación **{SANKEY_METHOD}**. "
            "Calculala en la pestaña Calidad y aparece acá cuando termine.",
            icon="⏳",
        )
        return

    results = flow["results_ev"]
    n_forums = len(results["detail"]["forums"])
    networks = results["detail"]["sources"]
    network_ids = sorted(networks, key=int)
    rows_by_id = {r["id_dt"]: r for r in rows}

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
        return

    # Arriba del gráfico: con muchos tópicos el Sankey es alto, y una leyenda
    # abajo no se ve sin bajar.
    if color_by != NO_COLOR:
        legend = metric_legend(rows, color_by)
        if legend is None:
            st.caption(f"Ningún tópico tiene {METRICS[color_by][0]}: quedan todos en gris. "
                       "Calculá su evaluación en la pestaña Calidad.")
        else:
            st.markdown(_color_legend(legend), unsafe_allow_html=True)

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
    st.caption(" ".join(notes))


# ── Tópicos ───────────────────────────────────────────────────────────────────
def _quality_table(rows: list[dict]):
    """La tabla de calidad, peores primero, con las celdas que disparan una
    alerta marcadas en rojo."""
    ordered = sorted(rows, key=lambda r: (
        -len(r["alerts"]),
        r["npmi"] if r["npmi"] is not None else float("inf"),
    ))
    table = pd.DataFrame([{
        "Tópico": f"T{r['number']}" + (" · sin tópico" if r["is_outlier"] else ""),
        "Palabras": ", ".join(r["words"]),
        "Alertas": ", ".join(ALERTS[a][0] for a in r["alerts"]),
        "Mensajes": r["messages"],
        "% del run": r["share"],
        "NPMI": r["npmi"],
        "NPMI pond.": r["npmi_weighted"],
        "C_V": r["cv"],
        "Lift": r["lift"],
        "Mejor en otro": r["better_elsewhere"],
        "Cobertura cero": r["zero_coverage"],
        "Propias": r["exclusive_words"],
        "Evaluadas": r["words_evaluated"],
        "Similitud": r["similarity"],
        "Más parecido a": f"T{r['nearest_number']}" if r["nearest_number"] else None,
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
        "NPMI pond.": "{:.3f}",
        "C_V": "{:.3f}",
        "Lift": "{:.2f}",
        "Mejor en otro": "{:.0%}",
        "Cobertura cero": "{:.0%}",
        "Propias": "{:.0f}",
        "Evaluadas": "{:.0f}",
        "Similitud": "{:.2f}",
        "Reparto entre redes": "{:.2f}",
    }, na_rep="—")


def topics_section(rows: list[dict], results: dict[str, dict]):
    st.subheader("🩺 Calidad por tópico")
    if not rows:
        st.info(
            "Esta tabla cruza el resultado por tópico de las evaluaciones. "
            "Calculá al menos una en la pestaña Calidad y aparece acá cuando termine.",
            icon="⏳",
        )
        return

    st.dataframe(
        _quality_table(rows),
        hide_index=True,
        use_container_width=True,
        column_config={
            "Palabras": st.column_config.Column(width="medium"),
            "Alertas": st.column_config.Column(width="medium"),
            "NPMI": st.column_config.Column(
                help="Si sus palabras top aparecen juntas en los mensajes. De -1 a 1; 0 = azar."),
            "NPMI pond.": st.column_config.Column(
                help="La NPMI con cada par de palabras ponderado por su peso en el tópico. "
                     "Más alta que la NPMI: sus palabras principales son las coherentes."),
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
            "Similitud": st.column_config.Column(
                help="Coseno con el tópico que más se le parece, según los pesos de sus "
                     "palabras top. De 0 (no comparten palabras) a 1 (iguales)."),
            "Más parecido a": st.column_config.Column(
                help="El tópico con el que tiene esa similitud."),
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

    st.subheader("👯 Pares de tópicos más parecidos")
    if "topic_similarity" not in results:
        st.info(
            "Salen de la evaluación **topic_similarity**. Calculala en la pestaña "
            "Calidad y aparecen acá cuando termine.",
            icon="⏳",
        )
        return
    pairs = similar_pairs(results, rows)
    if not pairs:
        st.info(
            "Ningún par de tópicos comparte palabras entre sus top 10: no hay tópicos "
            "que se pisen.",
            icon="✅",
        )
        return
    st.dataframe(
        pd.DataFrame([{
            "Tópico": _topic_name(p["a"], words=5),
            "Se parece a": _topic_name(p["b"], words=5),
            "Similitud": p["value"],
            "Palabras compartidas": ", ".join(p["shared_words"]),
        } for p in pairs]),
        hide_index=True,
        use_container_width=True,
        column_config={
            "Similitud": st.column_config.NumberColumn(
                format="%.3f", help="Coseno entre los pesos de las top 10 palabras de los dos."),
        },
    )
    st.caption(
        f"Los {len(pairs)} pares con más similitud del run, que son los que guarda la "
        "evaluación. Comparten palabras con peso en los dos: candidatos a fusionar, o a "
        "revisar si esas palabras deberían ser stopwords."
    )


# ── Cómo se hizo ──────────────────────────────────────────────────────────────
def _params_text(params: dict | None) -> str:
    """`{"top_n": 10, "idiomas": ["es"]}` → `top_n = 10 · idiomas = es`."""
    def value_text(value) -> str:
        if isinstance(value, bool):
            return "sí" if value else "no"
        if isinstance(value, list):
            return ", ".join(str(v) for v in value)
        return str(value)

    if not params:
        return "—"
    return " · ".join(f"{key} = {value_text(value)}" for key, value in params.items())


def _filters_text(params: dict | None, sources: list[dict] | None) -> str:
    """Los filtros de un run y, en otra línea, sus fuentes. `foros` sale del
    volcado de `params_r`: son ids, y lo que dice qué entró son las fuentes."""
    filters = {key: value for key, value in (params or {}).items() if key != "foros"}
    return (
        f"**Filtros:** {_params_text(filters)}  \n"
        f"**Fuentes:** {texto_fuentes(sources)}"
    )


def _moment(value) -> str:
    """Una fecha de la API o de `results_ev`, hasta el minuto y sin la `T`."""
    return str(value).replace("T", " ")[:16] if value else "—"


def _run_setup(block: dict):
    """Los datos, el snapshot y el pipeline de un run: la parte de la ficha que
    tienen igual el run y el que entrenó su instancia."""
    run, snapshot, pipeline = block["run"], block.get("snapshot"), block["pipeline"]
    kind = "entrenamiento" if run.get("is_training_r") else "inferencia"

    c_run, c_snapshot = st.columns(2)
    c_run.markdown(
        f"**Run #{run['id_r']}** · {kind} · {_moment(run.get('date_r'))}  \n"
        f"{run.get('desc_r') or 'Sin descripción.'}  \n"
        # `sources` viene en la ficha con nombres: sirve igual para un run
        # importado, cuyos `id_f` no son los de esta base.
        f"{_filters_text(run.get('params_r'), block.get('sources'))}"
    )
    if snapshot:
        messages = snapshot.get("msg_qtty_ss")
        size = f" · {messages:,} mensajes" if messages is not None else ""
        c_snapshot.markdown(
            f"**Snapshot «{snapshot['name_ss']}»**{size} · cortado el "
            f"{_moment(snapshot.get('date_ss'))}  \n{snapshot.get('desc_ss') or ''}"
        )
    else:
        c_snapshot.markdown("**Sin snapshot**  \nCorrió contra todo lo que había en la base.")

    st.markdown(f"**Pipeline «{pipeline['name_pp']}»**  \n{pipeline.get('desc_pp') or ''}")
    st.dataframe(
        pd.DataFrame([{
            "Orden": step["order_ps"],
            "Paso": step["name_p"],
            "Versión": step["version_p"],
            "Parámetros": _params_text(step.get("params_p")),
        } for step in pipeline["steps"]]),
        hide_index=True,
        use_container_width=True,
        column_config={"Orden": st.column_config.NumberColumn(width="small")},
    )


def _left_out(results: dict) -> str:
    """Lo que un método dejó afuera de la medida, en una línea."""
    detail = results.get("detail") or {}
    notes = []
    # Una lista en la coherencia común, un dict por motivo en los métodos que
    # usan los pesos.
    skipped = detail.get("skipped") or []
    n_skipped = (sum(len(ids) for ids in skipped.values()) if isinstance(skipped, dict)
                 else len(skipped))
    if n_skipped:
        notes.append(f"{n_skipped} tópico(s) salteados")
    # El grupo sin tópico, cuando el método lo mide pero no lo cuenta en el
    # global (los que lo saltean ya lo listan en `skipped`).
    if detail.get("outliers"):
        notes.append("el grupo sin tópico, fuera del global")
    n_words = sum(len(words) for words in (detail.get("out_of_vocabulary") or {}).values())
    if n_words:
        notes.append(f"{n_words} palabra(s) fuera del vocabulario")
    for key, label in (("messages_without_text", "mensaje(s) sin texto"),
                       ("messages_without_topic", "mensaje(s) sin tópico conocido")):
        if detail.get(key):
            notes.append(f"{detail[key]:,} {label}")
    empty = (results.get("global") or {}).get("topics_without_messages") or []
    if empty:
        notes.append(f"{len(empty)} tópico(s) sin mensajes")
    return " · ".join(notes) or "Nada"


def setup_section(ficha: dict | None, err_ficha: str | None, run: dict | None,
                  evaluations: list[dict]):
    if ficha is not None:
        model, instance = ficha["model"], ficha["model_instance"]
        st.subheader("🧠 Modelo e instancia")
        st.markdown(
            f"**{model['name_mdl']}** · instancia «{instance['name_mi']}»  \n"
            f"{model.get('desc_mdl') or ''}  \n"
            f"**Parámetros de la instancia:** {_params_text(instance.get('params_mi'))}"
        )

        st.subheader("⚙️ Este run")
        _run_setup(ficha)

        training = ficha.get("training_run")
        if training:
            st.subheader("🏋️ Run que entrenó la instancia")
            _run_setup(training)
        elif ficha["run"].get("is_training_r"):
            st.caption("Este run es el que entrenó la instancia.")
    else:
        # Sin ficha queda lo que trae el listado de runs: los nombres, sin los
        # parámetros de la instancia ni los pasos del pipeline.
        st.subheader("⚙️ Este run")
        st.info(
            "El detalle completo (parámetros de la instancia, pasos del pipeline y el "
            "run que la entrenó) sale de la ficha del run, que se arma cuando tiene "
            "alguna evaluación terminada.",
            icon="ℹ️",
        )
        if err_ficha:
            st.caption(err_ficha)
        if run:
            kind = "entrenamiento" if run.get("is_training_r") else "inferencia"
            st.markdown(
                f"**Run #{run['id_r']}** · {kind} · {_moment(run.get('date_r'))}  \n"
                f"{run.get('desc_r') or 'Sin descripción.'}  \n"
                f"**Modelo:** {run.get('modelo') or '—'} · instancia «{run.get('instancia') or '—'}»  \n"
                f"**Pipeline:** {run.get('pipeline') or '—'}  \n"
                f"**Snapshot:** {run.get('snapshot') or 'sin snapshot'}  \n"
                f"{_filters_text(run.get('params_r'), fuentes_de_params(run.get('params_r'), cargar_redes()))}"
            )

    st.subheader("📏 Cómo se evaluó")
    done = [ev for ev in evaluations if ev.get("results_ev")]
    if not done:
        st.caption("Todavía no terminó ninguna evaluación de este run.")
        return
    st.dataframe(
        pd.DataFrame([{
            "Método": ev["name_em"],
            "Estado": ev["status_ev"],
            "Versión": ev["results_ev"].get("version"),
            "Parámetros": _params_text(ev["results_ev"].get("params")),
            "Calculada": _moment(ev["results_ev"].get("date")),
            "Quedó afuera": "—" if "error" in ev["results_ev"] else _left_out(ev["results_ev"]),
        } for ev in done]),
        hide_index=True,
        use_container_width=True,
        column_config={
            "Versión": st.column_config.NumberColumn(
                width="small",
                help="Versión del formato y del criterio del resultado. Si difiere entre dos "
                     "runs, sus números pueden no ser comparables: recalculá el más viejo."),
            "Quedó afuera": st.column_config.Column(
                help="Tópicos, palabras o mensajes que el método no pudo medir. El detalle "
                     "está en cada evaluación, en la pestaña Calidad."),
        },
    )


# ── Guía de métricas ──────────────────────────────────────────────────────────
def guide_section():
    st.markdown(INTRO)
    for group, names in GROUPS.items():
        st.markdown(f"**{group}**")
        for name in names:
            entry = GUIDE[name]
            with st.expander(f"{entry['title']} · `{name}`"):
                st.markdown("\n\n".join(
                    f"**{label}.** {entry[field]}" for field, label in FIELDS.items()
                ))

    # Un método dado de alta en el catálogo después de escribir la guía.
    methods, _ = fetch("/evaluation-methods")
    missing = [m for m in methods or [] if m["name_em"] not in GUIDE]
    if missing:
        st.markdown("**Sin entrada en la guía todavía**")
        st.markdown("\n".join(
            f"- `{m['name_em']}`: {m.get('desc_em') or 'sin descripción'}" for m in missing
        ))

    st.markdown("**Alertas de la tabla de tópicos**")
    st.markdown("\n".join(f"- **{label}**: {why}" for label, why in ALERTS.values()))
    st.caption(
        "Los umbrales son fijos y salen de los primeros runs de BTM: sirven para saber "
        "qué tópicos mirar primero, no para descartarlos solos."
    )


# ── Pestañas ──────────────────────────────────────────────────────────────────
tab_quality, tab_charts, tab_topics, tab_setup, tab_guide, tab_compare = st.tabs([
    "📏 Calidad", "📊 Gráficos", "🩺 Tópicos", "🧾 Cómo se hizo",
    "📚 Guía de métricas", "📈 Comparar runs",
])

with tab_quality:
    st.subheader("🌐 Resumen del run")
    quality_summary(quality_rows, results)
    st.subheader("📏 Evaluaciones del run")
    evaluations_panel()

with tab_charts:
    scatter_section(quality_rows)
    st.divider()
    flow_section(evaluations, rows, run_key)

with tab_topics:
    topics_section(quality_rows, results)

with tab_setup:
    own_run = None if imported else next((r for r in model_runs if r["id_r"] == run_id), None)
    setup_section(ficha, err_ficha, own_run, evaluations)

with tab_guide:
    guide_section()

with tab_compare:
    st.markdown(
        "Para ponerlo al lado de otros runs —sueltos, propios o importados, o una grilla "
        "entera— está la página **📈 Comparar runs**: las métricas que elijas en una tabla y "
        "en gráficos, qué pasa tópico por tópico y cómo se hizo cada uno. Avisa si los runs "
        "no son comparables entre sí (otro snapshot, otros filtros, otro pipeline)."
    )
    if st.button("📈 Comparar este run con otros", key=f"comparar_{run_key}"):
        st.session_state[PRESELECT] = preselection(runs=[(IMPORTED if imported else OWN, run_id)])
        st.switch_page("pages/Comparar.py")

st.divider()
st.caption(
    "🚧 Próximamente en esta página: evolución temporal de los tópicos y mensajes "
    "representativos por tópico."
)
