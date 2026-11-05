"""
Página: Explorador de Tópicos.

Para un run de modelo terminado muestra, en una pestaña cada cosa:
- Calidad: los números globales del run y sus evaluaciones (qué métodos se
  aplicaron, en qué estado están y su resultado), con un botón para encolar
  los que faltan o recalcular los que ya terminaron.
- Gráficos: coherencia contra lift normalizado, y el flujo de redes y foros a tópicos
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

import os
import sys
import time

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

# Asegurar que components/ esté en el path cuando se corre desde pages/
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from components.api import fetch, fetch_binario, subir_archivo
from components.comparison import IMPORTED, OWN, PRESELECT, is_embedding, preselection
from components.colores import color_red
from components.metric_guide import FIELDS, GROUPS, GUIDE, INTRO
from components.sankey import LEVEL_SOURCE, LEVELS, build_sankey
from components.sidebar import render_sidebar
from components.sources import cargar_redes, fuentes_de_params, texto_fuentes
from components.topic_quality import (
    ALERTS, METHOD_HINTS, METRICS, NPMI_RANDOM, finished_results,
    metric_colors, metric_legend, metric_summary, similar_pairs, topic_hover, topic_rows,
)
from components.ui import ESTADOS_REACTIVABLES, badge_md, celda_miles, numero, param_chips, value_text

st.set_page_config(
    page_title="Tópicos · ReTópico",
    page_icon="static/retopico_icono.svg",
    layout="wide",
    initial_sidebar_state="expanded",
)

REFRESH_EVALUATIONS = "5s"
# Cuánto queda marcada como "recién terminada" una evaluación (el destello). Más
# que un refresco del panel, para que el destello no se corte a la mitad.
JUST_FINISHED_SECS = 8

# El método de la tabla `evaluation_method` que alimenta el Sankey.
SANKEY_METHOD = "source_flow"

# Foros que se muestran por defecto antes de agrupar el resto en "Otros".
DEFAULT_TOP_FORUMS = 10

# Tópicos del Sankey por defecto: los de más mensajes. Con todos (cientos), el
# gráfico mide miles de píxeles de alto y no se lee.
DEFAULT_TOP_TOPICS = 30

# Cuántos runs, de los más nuevos, se miran para arrancar la página en uno con
# evaluaciones terminadas. Más atrás, arranca en el primero.
LATEST_SCAN = 20

# Qué columna de la tabla de calidad se marca con cada alerta.
ALERT_COLUMN = {
    "random": "Lift normalizado",
    "catchall": "Mejor en otro",
    "incoherent": "NPMI",
    "similar": "Similitud",
    "template": "Cobertura cero",
    "few_words": "Evaluadas",
    "marginal": "% del run",
}
ALERT_CELL_STYLE = "background-color: rgba(200,80,60,.16)"

# Filtro de tópicos del Sankey.
TOPICS_ALL, TOPICS_ALERT, TOPICS_OK, TOPICS_PICK = "all", "alert", "ok", "pick"
TOPIC_FILTERS = {
    TOPICS_ALL: "Todos",
    TOPICS_ALERT: "Con alguna alerta",
    TOPICS_OK: "Sin alertas",
    TOPICS_PICK: "Elegir…",
}
NO_COLOR = "none"

# Color e ícono de cada grupo de métodos, en el orden de GROUPS (la guía): el
# mismo color marca el método en toda la página. Celeste son las palabras,
# ámbar la asignación de mensajes, verde lo descriptivo.
GROUP_STYLE = [("blue", "text_fields", "palabras"), ("orange", "forum", "asignación"),
               ("green", "insights", "descriptiva")]
METHOD_STYLE = {name: style for names, style in zip(GROUPS.values(), GROUP_STYLE)
                for name in names}
DEFAULT_STYLE = ("gray", "help", "otro")
# Los mismos colores en hex, para lo que no lee Markdown (las tablas). Son los
# del tema: si cambia el tema, cambian acá.
GROUP_HEX = {"blue": "#7FB5E0", "orange": "#E0A458", "green": "#8DB580"}


def _group_badge(name_em: str) -> str:
    color, icon, label = METHOD_STYLE.get(name_em, DEFAULT_STYLE)
    return f":{color}-badge[:material/{icon}: {label}]"

render_sidebar()
for text, icon in st.session_state.pop("_topicos_toasts", []):
    st.toast(text, icon=icon)

st.title("Explorador de tópicos")
st.caption(
    "Elegí un run de modelo para ver sus evaluaciones y cómo se reparten sus "
    "tópicos entre redes sociales y foros."
)


def _run_label(run: dict) -> str:
    kind = "entrenamiento" if run.get("is_training_r") else "inferencia"
    description = run.get("desc_r") or f"Tarea {run['id_r']}"
    return f"#{run['id_r']} · {run.get('modelo') or '—'} · {kind} · {description}"


def _headline(name_em: str, summary: dict) -> tuple[float, str | None] | None:
    """El número que resume un resultado global y cómo leerlo. En la cobertura
    es el lift normalizado y no `value` (el lift crudo), que infla a los
    tópicos chicos: el crudo queda en la explicación, de referencia."""
    if name_em == "assignment_coverage" and summary.get("lift_normalized") is not None:
        return (summary["lift_normalized"],
                f"lift normalizado · {METHOD_HINTS['lift_normalized']} · "
                f"lift crudo {summary['value']}")
    if "value" in summary:
        return summary["value"], METHOD_HINTS.get(name_em)
    return None


def _summary(name_em: str, results: dict | None) -> str:
    """Una línea con el resultado global, para la tabla del panel. Con la
    escala al lado: un 0,06 de NPMI y un 2,4 de lift no se leen igual."""
    if not results:
        return "—"
    if "error" in results:
        return f":red[error: {results['error']}]"
    summary = results.get("global", {})
    if (headline := _headline(name_em, summary)) is not None:
        value, hint = headline
        return f"**{value}**" + (f"  \n<small>{hint}</small>" if hint else "")
    if "messages" in summary:
        return f"{numero(summary['messages'])} mensajes"
    return str(summary)[:80]


def _topic_name(row: dict, words: int = 3) -> str:
    if row.get("is_outlier"):
        return f"T{row['number']} · sin tópico"
    return f"T{row['number']} · {', '.join(row['words'][:words])}"


def _imported_label(run: dict) -> str:
    description = run.get("desc_ir") or "sin descripción"
    return (f"importado · {run['author_ir']} · #{run['origin_id_r_ir']} · "
            f"{run.get('model_ir') or '—'} · {description}")


def _evaluations_endpoint(selection: tuple[bool, int]) -> str:
    """De dónde salen las evaluaciones del run elegido. Las dos rutas
    devuelven la misma forma."""
    imported, run_id = selection
    return f"/runs-importados/{run_id}/evaluations" if imported else f"/runs/{run_id}/evaluations"


@st.cache_data(ttl=60, show_spinner=False)
def _latest_evaluated(run_ids: tuple[int, ...]) -> int | None:
    """El primer run de la lista (la API los da del más nuevo al más viejo) con
    alguna evaluación terminada. Mira los primeros LATEST_SCAN."""
    for id_r in run_ids[:LATEST_SCAN]:
        evaluations, err = fetch(f"/runs/{id_r}/evaluations")
        if not err and any(ev["status_ev"] == "FINISHED" for ev in evaluations or []):
            return id_r
    return None


def share_panel(selection: tuple[bool, int] | None):
    """Exportar la ficha del run propio elegido e importar la de otra persona."""
    with st.expander("Compartir un run: exportar su ficha o importar la de otra persona"):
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
                    "Preparar ficha", key=f"prep_ficha_{id_r}", width="stretch",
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
                        "Descargar ficha", icon=":material/download:",
                        data=ficha,
                        file_name=f"run_{id_r}_ficha.json",
                        mime="application/json",
                        key=f"dl_ficha_{id_r}",
                        width="stretch",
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
            if st.button("Importar", icon=":material/upload:", key="importar_ficha",
                         disabled=uploaded is None, width="stretch"):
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
        icon=":material/move_to_inbox:",
    )
    if c_delete.button("Quitar", key=f"delete_imported_{id_ir}", width="stretch",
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
# Sin selección, el más nuevo con algo para mostrar: el primero de la lista puede
# tener todas sus evaluaciones en cola, y la página arrancaría vacía.
if "topicos_run" not in st.session_state and model_runs:
    if (latest := _latest_evaluated(tuple(r["id_r"] for r in model_runs))) is not None:
        st.session_state["topicos_run"] = (False, latest)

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
        "Todavía no hay runs de modelo terminados. Encolá uno desde **Tareas**, "
        "o importá la ficha de un run de otra persona.",
        icon=":material/inbox:",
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
         "de coherencia contra lift normalizado y a la tabla de tópicos, para ver cuánto cambian. "
         "El valor global de cada evaluación no lo cuenta nunca.",
):
    quality_rows = rows


# ── Calidad ───────────────────────────────────────────────────────────────────
HISTOGRAM_BINS = 24


def _histogram(rows: list[dict], key: str) -> list[int] | None:
    """Cuántos tópicos caen en cada tramo de la métrica, para el mini-gráfico
    de su tarjeta: la mediana sola no dice si los tópicos son parejos o si hay
    dos grupos."""
    values = [r[key] for r in rows if r.get(key) is not None]
    if len(values) < 2:
        return None
    return pd.cut(pd.Series(values), HISTOGRAM_BINS).value_counts(sort=False).tolist()


def _lift_card(col, rows: list[dict], results: dict[str, dict]):
    """La tarjeta de la asignación: el lift normalizado de un mensaje típico,
    con el uso, los outliers y el lift crudo debajo. El crudo infla a los
    tópicos chicos (su techo es enorme), así que va de referencia y no de
    número principal.

    El normalizado y el uso no cuentan a los outliers, así que un modelo los
    puede mejorar mandándoles mensajes: por eso se muestra cuántos hay y el
    uso también sobre el total."""
    col.markdown(_group_badge("assignment_coverage"))
    coverage = (results.get("assignment_coverage") or {}).get("global") or {}
    normalized = coverage.get("lift_normalized")
    if normalized is None:
        col.metric(METRICS["lift"][0], "—", help="Método sin calcular.")
        return
    col.metric("Lift normalizado · por mensaje", f"{normalized:.3f}",
               # Como en las otras tarjetas: la cantidad de tópicos del
               # histograma, no un cambio.
               delta=f"{sum(1 for r in rows if r.get('lift_normalized') is not None)} tópicos",
               delta_arrow="off", delta_color=METHOD_STYLE["assignment_coverage"][0],
               chart_data=_histogram(rows, "lift_normalized"), chart_type="bar",
               help=METHOD_HINTS["lift_normalized"]
                    + ". El gráfico es la distribución entre los tópicos.")
    # Mensajes con texto: de tópicos reales (los del global) y outliers.
    with_topic = coverage.get("messages") or 0
    outliers = coverage.get("messages_outlier") or 0
    if coverage.get("zero_coverage") is not None and with_topic:
        using = with_topic * (1 - coverage["zero_coverage"])
        text = f"usan sus palabras: {using / with_topic:.0%} de los mensajes sin outliers"
        if outliers:
            text += f" ({using / (with_topic + outliers):.0%} con outliers)"
        col.caption(text)
    if outliers:
        col.caption(f"outliers: {outliers / (with_topic + outliers):.1%} de los mensajes, "
                    "fuera del lift y del uso")
    raw = metric_summary(rows, "lift")
    if raw is not None:
        weighted = "—" if raw["weighted"] is None else f"{raw['weighted']:.3f}"
        col.caption(f"lift crudo · mediana {raw['median']:.3f} · media {raw['mean']:.3f} · "
                    f"ponderada {weighted}")


def quality_summary(rows: list[dict], results: dict[str, dict]):
    """Los números globales del run: las métricas por tópico resumidas, y la
    diversidad y la similitud, que son del run entero."""
    if not rows:
        st.info(
            "Todavía no hay evaluaciones terminadas para este run. Calculalas acá "
            "abajo y el resumen aparece cuando terminen.",
            icon=":material/hourglass_empty:",
        )
        return

    cols = [c.container(border=True, height="stretch", key=f"tarjeta_{i}")
            for i, c in enumerate(st.columns(3))]
    method_of = {"npmi": "coherence_npmi", "cv": "coherence_cv"}
    for col, key in zip(cols, method_of):
        col.markdown(_group_badge(method_of[key]))
        label = METRICS[key][0]
        summary = metric_summary(rows, key)
        if summary is None:
            col.metric(label, "—", help="Método sin calcular.")
            continue
        col.metric(f"{label} · mediana", f"{summary['median']:.3f}",
                   # El delta no es un cambio: es la cantidad de tópicos del
                   # histograma, y está porque sin delta el gráfico sale gris.
                   delta=f"{sum(1 for r in rows if r.get(key) is not None)} tópicos",
                   delta_arrow="off", delta_color=METHOD_STYLE[method_of[key]][0],
                   chart_data=_histogram(rows, key), chart_type="bar",
                   help="El gráfico es la distribución entre los tópicos.")
        weighted = "—" if summary["weighted"] is None else f"{summary['weighted']:.3f}"
        col.caption(f"media {summary['mean']:.3f} · ponderada por mensajes {weighted}")
    _lift_card(cols[2], rows, results)

    cols = [c.container(border=True, height="stretch", key=f"tarjeta_{i + 3}")
            for i, c in enumerate(st.columns(3))]
    cols[0].markdown(_group_badge("topic_diversity"))
    cols[1].markdown(_group_badge("topic_similarity"))
    cols[2].markdown(":red-badge[:material/flag: alertas]")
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
            icon=":material/inbox:",
        )
        return

    # Las ubicaciones del mapa de tópicos no son métricas: se calculan y se miran
    # en Comparar runs. Acá su detalle volcaría cientos de KB de vectores.
    map_variants = [m for m in methods if is_embedding(m["name_em"])]
    methods = [m for m in methods if not is_embedding(m["name_em"])]
    if map_variants:
        st.caption("Las ubicaciones para el mapa de tópicos ("
                   + ", ".join(f"`{m['name_em']}`" for m in map_variants)
                   + ") se calculan desde la pestaña Mapa de Comparar runs.")

    by_method = {ev["id_em"]: ev for ev in evaluations}
    just_finished = st.session_state.get(f"_just_finished_{current}", {})
    for m in methods:
        ev = by_method.get(m["id_em"])
        status = ev["status_ev"] if ev else None
        c_name, c_status, c_result, c_action = st.columns([3, 1.2, 4, 1.5], vertical_alignment="center")
        color = METHOD_STYLE.get(m["name_em"], DEFAULT_STYLE)[0]
        c_name.markdown(f":{color}[**{m['name_em']}**]  \n<small>{m.get('desc_em') or ''}</small>",
                        unsafe_allow_html=True)
        # La key lleva el estado: el CSS de animaciones hace latir la de RUNNING
        # y destellar la recién terminada (al cambiar la key, el elemento es
        # nuevo y la animación corre una sola vez).
        recent = time.time() - just_finished.get(m["id_em"], 0) < JUST_FINISHED_SECS
        # Del ancho de la badge, para que el anillo la rodee a ella y no a la columna.
        c_status.container(key=f"estado_{m['id_em']}_{status}" + ("_recien" if recent else ""),
                           width="content").markdown(badge_md(status))
        c_result.markdown(_summary(m["name_em"], ev["results_ev"] if ev else None),
                          unsafe_allow_html=True)

        # Se ofrece si nunca corrió, si hay que reintentarlo o si ya terminó
        # (recalcular: cuando cambió el método, el resultado guardado queda
        # viejo). Nunca sobre un run importado: sus mensajes no están en esta
        # base.
        recalculate = status == "FINISHED"
        if not imported and (status is None or status in ESTADOS_REACTIVABLES or recalculate):
            label = ("Calcular" if status is None
                     else "Recalcular" if recalculate else "Reintentar")
            if c_action.button(label, key=f"eval_{current_run}_{m['id_em']}",
                               width="stretch",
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
    finished = before - pending
    if finished:
        names = {m["id_em"]: m["name_em"] for m in methods}
        now = time.time()
        st.session_state[f"_just_finished_{current}"] = {i: now for i in finished}
        st.session_state["_topicos_toasts"] = [
            _finished_toast(names.get(i, f"método {i}"), by_method.get(i)) for i in finished
        ]
        st.rerun(scope="app")


def _finished_toast(name_em: str, ev: dict | None) -> tuple[str, str]:
    """El aviso de una evaluación que dejó de estar pendiente: terminó, falló o
    desapareció (la borraron)."""
    if ev is None:
        return f"**{name_em}** ya no está en la cola.", ":material/info:"
    if ev["status_ev"] != "FINISHED":
        return f"**{name_em}** terminó con error.", ":material/error:"
    summary = (ev.get("results_ev") or {}).get("global", {})
    if (headline := _headline(name_em, summary)) is not None:
        detail = f" · {headline[0]}"
    elif "messages" in summary:
        detail = f" · {numero(summary['messages'])} mensajes"
    else:
        detail = ""
    return f"**{name_em}** terminó{detail}", ":material/check_circle:"


# ── Gráficos ──────────────────────────────────────────────────────────────────
def _quality_scatter(rows: list[dict]) -> go.Figure | None:
    """NPMI contra lift normalizado, un punto por tópico. El normalizado y no
    el crudo: el crudo de un tópico chico llega a cientos (su techo es enorme)
    y aplastaría al resto contra el piso. El crudo y su techo van en el hover."""
    points = [r for r in rows if r["npmi"] is not None and r["lift_normalized"] is not None]
    if not points:
        return None
    df = pd.DataFrame([{
        "Tópico": _topic_name(r, words=5),
        "T": f"T{r['number']}",
        "NPMI": r["npmi"],
        "Lift normalizado": r["lift_normalized"],
        "Lift": r["lift"],
        "Techo del lift": r["lift_max"],
        "Mensajes": r["messages"] or 0,
        "Reparto entre redes": r["source_entropy"],
        "Alertas": ", ".join(ALERTS[a][0] for a in r["alerts"]) or "—",
    } for r in points])
    has_entropy = df["Reparto entre redes"].notna().any()
    fig = px.scatter(
        df, x="NPMI", y="Lift normalizado", size="Mensajes", text="T",
        color="Reparto entre redes" if has_entropy else None,
        range_color=(0, 1),
        hover_name="Tópico",
        hover_data={"T": False, "NPMI": ":.3f", "Lift normalizado": ":.3f", "Lift": ":.2f",
                    "Techo del lift": ":.2f", "Mensajes": ":,",
                    "Reparto entre redes": ":.2f", "Alertas": True},
        size_max=40,
    )
    fig.update_traces(textposition="top center", textfont_size=10)
    fig.add_hline(y=0, line_dash="dot", line_color="#94a3b8",
                  annotation_text="lift = azar", annotation_position="bottom right")
    fig.add_vline(x=NPMI_RANDOM, line_dash="dot", line_color="#94a3b8",
                  annotation_text="NPMI = azar", annotation_position="top left")
    fig.update_layout(height=520, margin=dict(l=10, r=10, t=30, b=10),
                      paper_bgcolor="rgba(0,0,0,0)")
    return fig


def scatter_section(rows: list[dict]):
    st.subheader(":blue[:material/scatter_plot:] Coherencia contra lift normalizado")
    fig = _quality_scatter(rows)
    if fig is None:
        st.info(
            "El gráfico cruza las evaluaciones **coherence_npmi** y "
            "**assignment_coverage**. Calculalas en la pestaña Calidad y aparece acá "
            "cuando terminen.",
            icon=":material/hourglass_empty:",
        )
        return
    st.plotly_chart(fig, width="stretch")
    st.caption(
        "Arriba a la derecha, tópicos sanos. **NPMI alta y lift bajo**: las palabras "
        "tienen sentido pero el tópico junta mensajes que no las usan (cajón de "
        "sastre). **NPMI baja y lift alto**: pocas palabras que se repiten mucho "
        "(fórmulas, spam). Abajo a la izquierda, candidatos a descartar o fusionar. "
        "El lift normalizado llega hasta 1 (sus palabras sólo aparecen en sus mensajes), "
        "con 0 en el azar, así que tópicos chicos y grandes se comparan en la misma escala; "
        "por debajo de 0 está peor que el azar, y un tópico grande puede bajar de -1. "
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
        'font-size:.85rem;margin:.25rem 0 .5rem">'
        f'<span>Color de los tópicos: <b>{legend["label"]}</b></span>'
        f'<span>{start} ({first:.3g})</span>'
        f'<span style="{swatch};width:200px;'
        f'background:linear-gradient(to right, {", ".join(legend["colors"])})"></span>'
        f'<span>{end} ({last:.3g})</span>'
        f'{missing}'
        '<span style="opacity:.7">· según el puesto de cada tópico en el ranking, '
        'no su valor</span>'
        '</div>'
    )


def _network_legend(networks: dict, network_ids: list, picked: list) -> str:
    """Un punto del color de cada red, como en el Sankey; las que se filtraron
    quedan tenues."""
    dot = "display:inline-block;width:9px;height:9px;border-radius:50%;margin-right:.35rem"
    items = "".join(
        f'<span style="opacity:{1 if sm in picked else .35};white-space:nowrap">'
        f'<span style="{dot};background:{color_red(networks[sm], i)}"></span>{networks[sm]}</span>'
        for i, sm in enumerate(network_ids)
    )
    return ('<div style="display:flex;flex-wrap:wrap;gap:.4rem 1.1rem;font-size:.85rem;'
            f'margin:.1rem 0 .4rem">{items}</div>')


def flow_section(evaluations: list[dict], rows: list[dict], run_key: str):
    st.subheader(":green[:material/account_tree:] Flujo de redes y foros a tópicos")

    flow = next((ev for ev in evaluations if ev["name_em"] == SANKEY_METHOD), None)
    if flow is None or flow["status_ev"] != "FINISHED" or not flow.get("results_ev"):
        st.info(
            f"El gráfico sale de la evaluación **{SANKEY_METHOD}**. "
            "Calculala en la pestaña Calidad y aparece acá cuando termine.",
            icon=":material/hourglass_empty:",
        )
        return

    results = flow["results_ev"]
    n_forums = len(results["detail"]["forums"])
    networks = results["detail"]["sources"]
    network_ids = sorted(networks, key=int)
    rows_by_id = {r["id_dt"]: r for r in rows}

    c_level, c_top, c_top_topics = st.columns([2, 1.5, 1.5])
    level = c_level.segmented_control(
        "Nivel",
        options=list(LEVELS),
        format_func=LEVELS.get,
        default=next(iter(LEVELS)),
        required=True,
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
    topic_filter = c_topics.segmented_control(
        "Tópicos",
        options=list(TOPIC_FILTERS),
        format_func=TOPIC_FILTERS.get,
        default=TOPICS_ALL,
        required=True,
        key="topicos_filtro",
    )
    # Las claves llevan el run: cada run tiene sus redes y sus tópicos, y una
    # selección vieja con opciones que ya no existen rompería el widget.
    # Pills y no multiselect: con media docena de redes, el multiselect escondía
    # las elegidas detrás de un scroll.
    picked_networks = c_networks.pills(
        "Redes",
        options=network_ids,
        default=network_ids,
        format_func=networks.get,
        selection_mode="multi",
        # En una columna no bajan de línea solas (Streamlit 1.63+).
        wrap=True,
        key=f"topicos_redes_{run_key}",
    ) or []
    color_by = c_color.selectbox(
        "Colorear tópicos por",
        options=[NO_COLOR, *METRICS],
        format_func=lambda k: "Nada" if k == NO_COLOR else METRICS[k][0],
        key="topicos_color",
    )

    st.markdown(_network_legend(networks, network_ids, picked_networks), unsafe_allow_html=True)

    # Con muchos tópicos, sólo los de más mensajes (dentro del filtro elegido).
    # No aplica a "Elegir…": ahí manda lo que se eligió.
    top_topics = c_top_topics.slider(
        "Tópicos a mostrar (los de más mensajes)",
        min_value=1,
        max_value=max(len(rows), 2),
        value=min(DEFAULT_TOP_TOPICS, len(rows)),
        disabled=topic_filter == TOPICS_PICK,
        key=f"topicos_top_topicos_{run_key}",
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
    candidates = [r for r in rows if topics is None or r["id_dt"] in topics]
    left_out = 0
    if topic_filter != TOPICS_PICK and len(candidates) > top_topics:
        biggest = sorted(candidates, key=lambda r: r["messages"] or 0, reverse=True)[:top_topics]
        topics = {r["id_dt"] for r in biggest}
        left_out = len(candidates) - top_topics
    filtered_networks = len(picked_networks) < len(network_ids)

    sankey = build_sankey(
        results, level, top_forums,
        topics=topics,
        networks=set(picked_networks) if filtered_networks else None,
        topic_colors=metric_colors(rows, color_by) if color_by != NO_COLOR else None,
        topic_extra_hover={r["id_dt"]: topic_hover(r) for r in rows},
    )
    if not sankey["value"]:
        st.info("Con estos filtros no queda ningún flujo para mostrar.", icon=":material/filter_alt_off:")
        return
    if left_out:
        st.caption(f"Se muestran los {top_topics} tópicos con más mensajes; quedan afuera "
                   f"{left_out}. Para ver uno en particular, usá «Elegir…».")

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
            line=dict(width=0),
        ),
        link=dict(
            source=sankey["source"],
            target=sankey["target"],
            value=sankey["value"],
            color=sankey["link_colors"],
            # Al pasar el mouse, el flujo se enciende: el mismo color, casi opaco.
            hovercolor=[c.rsplit(",", 1)[0] + ",0.9)" for c in sankey["link_colors"]],
            customdata=sankey["link_hover"],
            hovertemplate="%{customdata}<extra></extra>",
        ),
        # Sin el halo que Plotly les pone a las etiquetas: sobre el tema claro
        # las desenfoca.
        textfont=dict(shadow="none"),
    ))
    # Alto según la cantidad de nodos: con 20 tópicos a 600px las etiquetas se pisan.
    fig.update_layout(
        height=max(600, 28 * len(sankey["labels"])),
        font_size=12,
        # Punto de miles en el tooltip, como numero() (components/ui.py).
        separators=",.",
        margin=dict(l=10, r=10, t=10, b=10),
        paper_bgcolor="rgba(0,0,0,0)",
    )
    st.plotly_chart(fig, width="stretch")

    total = results["global"]["messages"]
    notes = [f"{numero(total)} mensajes del run, cada uno contado una vez en su tópico dominante."]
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
        "Lift normalizado": r["lift_normalized"],
        "Lift": r["lift"],
        "Techo del lift": r["lift_max"],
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
        "Mensajes": celda_miles,
        "% del run": "{:.1f}",
        "NPMI": "{:.3f}",
        "NPMI pond.": "{:.3f}",
        "C_V": "{:.3f}",
        "Lift normalizado": "{:.3f}",
        "Lift": "{:.2f}",
        "Techo del lift": "{:.1f}",
        "Mejor en otro": "{:.0%}",
        "Cobertura cero": "{:.0%}",
        "Propias": "{:.0f}",
        "Evaluadas": "{:.0f}",
        "Similitud": "{:.2f}",
        "Reparto entre redes": "{:.2f}",
    }, na_rep="—")


def topics_section(rows: list[dict], results: dict[str, dict]):
    st.subheader(":red[:material/flag:] Calidad por tópico")
    if not rows:
        st.info(
            "Esta tabla cruza el resultado por tópico de las evaluaciones. "
            "Calculá al menos una en la pestaña Calidad y aparece acá cuando termine.",
            icon=":material/hourglass_empty:",
        )
        return

    counts = {a: sum(1 for r in rows if a in r["alerts"]) for a in ALERTS}
    st.markdown(" ".join(f":red-badge[{ALERTS[a][0]} · {n}]" for a, n in counts.items() if n)
                or ":green-badge[:material/check: ningún tópico con alertas]")
    st.dataframe(
        _quality_table(rows),
        hide_index=True,
        width="stretch",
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
            "Lift normalizado": st.column_config.Column(
                help="Qué parte del camino entre el azar (0) y el techo de su lift (1) recorre: "
                     "1 es que sus palabras sólo aparecen en sus mensajes. Negativo es peor que "
                     "el azar, y en un tópico grande puede bajar de -1. Se compara entre "
                     "tópicos de distinto tamaño. Mide concentración, no uso: se lee con "
                     "«Cobertura cero»."),
            "Lift": st.column_config.Column(
                help="Cuánto usan sus mensajes sus palabras top, contra un mensaje al azar. "
                     "1 = azar. Crece cuanto más chico es el tópico: no se compara entre tópicos. "
                     "Un tópico cuyas palabras no usa ningún mensaje (o sin palabras) da 1: "
                     "su «Cobertura cero» es 100 %."),
            "Techo del lift": st.column_config.Column(
                help="El lift más alto que puede tener: mensajes del run / mensajes del tópico. "
                     "Es el de un tópico cuyas palabras sólo aparecen en sus mensajes."),
            "Mejor en otro": st.column_config.Column(
                help="Fracción de sus mensajes que las palabras de otro tópico cubrirían mejor."),
            "Cobertura cero": st.column_config.Column(
                help="Fracción de sus mensajes que no usa ninguna de sus palabras top."),
            "Propias": st.column_config.Column(
                help="Palabras de su top que no están en el top de ningún otro tópico."),
            "Evaluadas": st.column_config.Column(
                help="Palabras sueltas que entraron en la medida: las frases se separan "
                     "(«frente amplio» cuenta dos) y las que no aparecen en los mensajes quedan "
                     "afuera. Pocas: un LLM que escribió pocas palabras clave o un nombre "
                     "cortado en 100 caracteres."),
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
        for label, why in ALERTS.values():
            st.markdown(f":red[**{label}**] · {why}")
        st.caption(
            "Los umbrales son fijos y salen de los primeros runs de BTM: sirven para "
            "saber qué tópicos mirar primero, no para descartarlos solos. Están en "
            "`frontend/components/topic_quality.py`."
        )

    st.subheader(":violet[:material/join_inner:] Pares de tópicos más parecidos")
    if "topic_similarity" not in results:
        st.info(
            "Salen de la evaluación **topic_similarity**. Calculala en la pestaña "
            "Calidad y aparecen acá cuando termine.",
            icon=":material/hourglass_empty:",
        )
        return
    pairs = similar_pairs(results, rows)
    if not pairs:
        st.info(
            "Ningún par de tópicos comparte palabras entre sus top 10: no hay tópicos "
            "que se pisen.",
            icon=":material/check:",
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
        width="stretch",
        column_config={
            "Similitud": st.column_config.ProgressColumn(
                format="%.3f", min_value=0, max_value=1, color="violet",
                help="Coseno entre los pesos de las top 10 palabras de los dos."),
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


def _moment(value) -> str:
    """Una fecha de la API o de `results_ev`, hasta el minuto y sin la `T`."""
    return str(value).replace("T", " ")[:16] if value else "—"


def _date(value) -> str:
    """`2022-11-28` → `28/11/2022`."""
    if not value:
        return "—"
    y, m, d = str(value)[:10].split("-")
    return f"{d}/{m}/{y}"


def _recipe(ficha: dict, n_topics: int | None, n_messages: int | None):
    """La receta en cuatro tarjetas: de qué mensajes, cómo se limpiaron, con qué
    modelo y qué salió."""
    run, snapshot, pipeline = ficha["run"], ficha.get("snapshot"), ficha["pipeline"]
    model, instance = ficha["model"], ficha["model_instance"]
    params = run.get("params_r") or {}
    embeddings = (instance.get("params_mi") or {}).get("embeddings")

    cards = [
        ("blue", "database", "Datos",
         f"Snapshot «{snapshot['name_ss']}»" if snapshot else "Toda la base",
         [f"{_date(params.get('fecha_inicio'))} → {_date(params.get('fecha_fin'))}"
          if params.get("fecha_inicio") else "sin filtro de fechas",
          f"idiomas: {value_text(params['idiomas'])}" if params.get("idiomas")
          else "todos los idiomas"]),
        ("orange", "cleaning_services", "Preprocesamiento",
         pipeline["name_pp"].split(". ", 1)[-1],
         [f"{len(pipeline['steps'])} pasos"]),
        ("violet", "model_training", "Modelo",
         model["name_mdl"],
         [embeddings.split("/")[-1] if embeddings else instance["name_mi"],
          "entrenamiento" if run.get("is_training_r") else "inferencia"]),
        ("green", "hub", "Resultado",
         f"{n_topics} tópicos" if n_topics else "—",
         [f"{numero(n_messages)} mensajes" if n_messages else "sin source_flow",
          _moment(run.get("date_r"))]),
    ]
    for i, (col, (color, icon, step, title, notes)) in enumerate(zip(st.columns(len(cards)), cards)):
        with col.container(border=True, height="stretch", key=f"tarjeta_receta_{i}"):
            st.markdown(f":{color}-badge[:material/{icon}: {i + 1} · {step}]")
            st.markdown(f"#### :{color}[{title}]")
            st.caption("  \n".join(notes))


def _run_setup(block: dict):
    """Los datos y el pipeline de un run: la parte de la ficha que tienen igual
    el run y el que entrenó su instancia."""
    run, snapshot, pipeline = block["run"], block.get("snapshot"), block["pipeline"]

    st.markdown(":blue-badge[:material/database: Datos]")
    if snapshot:
        messages = snapshot.get("msg_qtty_ss")
        size = f" · {numero(messages)} mensajes" if messages is not None else ""
        st.caption(f"Snapshot «{snapshot['name_ss']}»{size} · cortado el "
                   f"{_moment(snapshot.get('date_ss'))}. {snapshot.get('desc_ss') or ''}")
    else:
        st.caption("Sin snapshot: corrió contra todo lo que había en la base.")
    # `foros` son ids del volcado de `params_r`; lo que dice qué entró son las fuentes.
    param_chips(run.get("params_r"), skip=frozenset({"foros"}), color="blue")
    # `sources` viene en la ficha con nombres: sirve igual para un run importado.
    st.caption(f"Fuentes: {texto_fuentes(block.get('sources'))}")

    st.space("small")
    st.markdown(f":orange-badge[:material/cleaning_services: Preprocesamiento] **{pipeline['name_pp']}**")
    if pipeline.get("desc_pp"):
        st.caption(pipeline["desc_pp"])
    for step in pipeline["steps"]:
        with st.expander(f":orange-badge[{step['order_ps']}] {step['name_p']} :gray[v{step['version_p']}]"):
            param_chips(step.get("params_p"), skip=frozenset({"modulo"}), color="orange")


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
            notes.append(f"{numero(detail[key])} {label}")
    empty = (results.get("global") or {}).get("topics_without_messages") or []
    if empty:
        notes.append(f"{len(empty)} tópico(s) sin mensajes")
    return " · ".join(notes) or "Nada"


def setup_section(ficha: dict | None, err_ficha: str | None, run: dict | None,
                  evaluations: list[dict]):
    if ficha is not None:
        model, instance = ficha["model"], ficha["model_instance"]
        flow = next((ev for ev in evaluations if ev["name_em"] == SANKEY_METHOD
                     and ev.get("results_ev") and "global" in ev["results_ev"]), None)
        n_messages = flow["results_ev"]["global"].get("messages") if flow else None
        st.subheader(":green[:material/conversion_path:] De los mensajes a los tópicos")
        st.caption(ficha["run"].get("desc_r") or "Sin descripción.")
        _recipe(ficha, len(ficha.get("topics") or {}) or None, n_messages)

        st.space("small")
        _run_setup(ficha)

        st.space("small")
        st.markdown(f":violet-badge[:material/model_training: Modelo] **{model['name_mdl']}**")
        st.caption(f"{model.get('desc_mdl') or ''}. Instancia «{instance['name_mi']}».")
        param_chips(instance.get("params_mi"), schema=model.get("params_mdl"), color="violet")

        training = ficha.get("training_run")
        if training:
            st.space("small")
            with st.expander(f"Run que entrenó la instancia: #{training['run']['id_r']}"):
                _run_setup(training)
        elif ficha["run"].get("is_training_r"):
            st.caption("Este run es el que entrenó la instancia.")
    else:
        # Sin ficha queda lo que trae el listado de runs: los nombres, sin los
        # parámetros de la instancia ni los pasos del pipeline.
        st.subheader("Este run")
        st.info(
            "El detalle completo (parámetros de la instancia, pasos del pipeline y el "
            "run que la entrenó) sale de la ficha del run, que se arma cuando tiene "
            "alguna evaluación terminada.",
            icon=":material/info:",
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
                f"**Snapshot:** {run.get('snapshot') or 'sin snapshot'}"
            )
            param_chips(run.get("params_r"), skip=frozenset({"foros"}))
            st.caption("Fuentes: " + texto_fuentes(
                fuentes_de_params(run.get("params_r"), cargar_redes())))

    st.space("small")
    st.subheader(":orange[:material/fact_check:] Cómo se evaluó")
    done = [ev for ev in evaluations if ev.get("results_ev")]
    if not done:
        st.caption("Todavía no terminó ninguna evaluación de este run.")
        return
    table = pd.DataFrame([{
            "Método": ev["name_em"],
            "Estado": {"FINISHED": "terminada"}.get(ev["status_ev"], ev["status_ev"].lower()),
            "Versión": ev["results_ev"].get("version"),
            "Parámetros": _params_text(ev["results_ev"].get("params")),
            "Calculada": _moment(ev["results_ev"].get("date")),
            "Quedó afuera": "—" if "error" in ev["results_ev"] else _left_out(ev["results_ev"]),
        } for ev in done])
    method_color = {name: GROUP_HEX[style[0]] for name, style in METHOD_STYLE.items()}
    st.dataframe(
        table.style.map(lambda name: f"color: {method_color.get(name, '')}", subset=["Método"]),
        hide_index=True,
        width="stretch",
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
    for (group, names), (color, icon, _) in zip(GROUPS.items(), GROUP_STYLE):
        title, _, question = group.partition(": ")
        st.space("small")
        st.markdown(f":{color}-badge[:material/{icon}: {title}]"
                    + (f" **{question}**" if question else ""))
        for name in names:
            entry = GUIDE[name]
            with st.expander(f":{color}[**{entry['title']}**] · `{name}`"):
                # Los títulos de cada campo, de FIELDS (components/metric_guide.py).
                st.markdown(entry["measures"])
                st.markdown(f":{color}-badge[{FIELDS['scale']}] {entry['scale']}")
                for field in ("read", "how", "limits"):
                    st.markdown(f":{color}[**{FIELDS[field]}.**] {entry[field]}")
                st.caption(f"{FIELDS['reference']}: {entry['reference']}")

    # Un método dado de alta en el catálogo después de escribir la guía.
    methods, _ = fetch("/evaluation-methods")
    missing = [m for m in methods or [] if m["name_em"] not in GUIDE]
    if missing:
        st.space("small")
        st.markdown(":gray-badge[:material/help: Sin entrada en la guía todavía]")
        st.markdown("\n".join(
            f"- `{m['name_em']}`: {m.get('desc_em') or 'sin descripción'}" for m in missing
        ))

    st.space("small")
    st.markdown(":red-badge[:material/flag: Alertas] **Qué marca cada alerta de la tabla de tópicos**")
    with st.container(border=True):
        for label, why in ALERTS.values():
            st.markdown(f":red[**{label}**] · {why}")
    st.caption(
        "Los umbrales son fijos y salen de los primeros runs de BTM: sirven para saber "
        "qué tópicos mirar primero, no para descartarlos solos."
    )


# ── Pestañas ──────────────────────────────────────────────────────────────────
tab_quality, tab_charts, tab_topics, tab_setup, tab_guide, tab_compare = st.tabs([
    "Calidad", "Gráficos", "Tópicos", "Cómo se hizo",
    "Guía de métricas", "Comparar runs",
])

with tab_quality:
    st.subheader(":blue[:material/monitoring:] Resumen del run")
    quality_summary(quality_rows, results)
    st.subheader(":orange[:material/fact_check:] Evaluaciones del run")
    evaluations_panel()

with tab_charts:
    scatter_section(quality_rows)
    st.space("medium")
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
        "entera— está la página **Comparar runs**: las métricas que elijas en una tabla y "
        "en gráficos, qué pasa tópico por tópico y cómo se hizo cada uno. Avisa si los runs "
        "no son comparables entre sí (otro snapshot, otros filtros, otro pipeline)."
    )
    if st.button("Comparar este run con otros", icon=":material/compare_arrows:", key=f"comparar_{run_key}"):
        st.session_state[PRESELECT] = preselection(runs=[(IMPORTED if imported else OWN, run_id)])
        st.switch_page("pages/Comparar.py")

st.space("medium")
st.caption(
    "Próximamente en esta página: evolución temporal de los tópicos y mensajes "
    "representativos por tópico."
)
