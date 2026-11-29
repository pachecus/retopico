"""
Página: Explorador de Tópicos.

Para un run de modelo terminado muestra, en una pestaña cada cosa:
- Calidad: los números globales del run y sus evaluaciones (qué métodos se
  aplicaron, en qué estado están y su resultado), con un botón para encolar
  los que faltan o recalcular los que ya terminaron.
- Gráficos: coherencia contra concentración ajustada, y el flujo de redes y foros a tópicos
  (Sankey), que sale de la evaluación `source_flow`, filtrable por red y por
  tópico y coloreable por una métrica.
- Tópicos: los `per_topic` de todas las evaluaciones cruzados en una tabla,
  con alertas, y los pares de tópicos más parecidos (ver
  `components/calidad_topicos.py`).
- Mapa: todos los tópicos como burbujas y todos los pares como líneas, con el
  grosor según palabras o hilos en común (ver `components/mapa_topicos.py`), y
  los mensajes crudos del tópico que se elija.
- En el tiempo: cuántos mensajes tuvo cada tópico por día, semana o mes, como
  ridgeline (cuánto pesó cada uno), como mapa de calor con el número en cada
  celda (y como tabla) y como ranking (quién lideró), ver
  `components/tendencias.py`.
- Cómo se hizo: modelo, instancia, snapshot y pipeline del run y del que
  entrenó su instancia, y con qué parámetros corrió cada evaluación.
- Guía de métricas: qué mide cada método y cómo leerlo (ver
  `components/guia_metricas.py`).
- Comparar runs: un botón que abre la página de comparación con este run ya
  elegido (ver `pages/Comparar.py`).

Casi nada se calcula acá: todo se lee de `results_ev` y de la ficha del run.
Lo único que se pide aparte es lo del mapa (los hilos compartidos y los
mensajes de un tópico) y los mensajes por día de En el tiempo, que la API saca
de la base a demanda.

Junto a los runs propios se listan los importados de otra base (su ficha, ver
"Compartir un run" en el README de `lib/evaluation`). Se ven igual, porque la
página sólo necesita los `results_ev`, pero son de sólo lectura: no se pueden
reevaluar sin los mensajes del original.

Evaluar no es sincrónico: la API encola y el orquestador de procesamiento
levanta la evaluación en su próximo ciclo. Por eso el panel se refresca solo.
"""

import time
from datetime import date

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

from components import mapa_topicos
from components.api import TIMEOUT_LARGO, fetch, fetch_binario, subir_archivo
from components.colores import TOPIC_COLOR, color_red, color_tema
from components.comparar import IMPORTED, OWN, PRESELECT, is_embedding, preselection
from components.estados import FINISHED, READY, RUNNING
from components.guia_metricas import FIELDS, GROUPS, GUIDE, INTRO
from components import tendencias
from components.sankey import LEVEL_SOURCE, LEVELS, build_sankey, topic_label, topic_numbers
from components.sidebar import render_sidebar
from components.fuentes import cargar_redes, fuentes_de_params, texto_fuentes
from components.calidad_topicos import (
    ALERTS, METHOD_HINTS, METRICS, NPMI_RANDOM, finished_results,
    metric_colors, metric_legend, metric_summary, similar_pairs, topic_hover, topic_rows,
)
from components.ui import (
    ESTADOS_REACTIVABLES, badge_md, celda_miles, numero, param_chips, resaltar, value_text,
)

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
    "random": "Concentración ajustada",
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
    es la concentración ajustada y no `value` (la concentración sin ajustar),
    que infla a los tópicos chicos: queda en la explicación, de referencia."""
    if name_em == "assignment_coverage" and summary.get("lift_normalized") is not None:
        return (summary["lift_normalized"],
                f"concentración ajustada · {METHOD_HINTS['lift_normalized']} · "
                f"concentración {summary['value']}")
    if "value" in summary:
        return summary["value"], METHOD_HINTS.get(name_em)
    return None


def _summary(name_em: str, results: dict | None) -> str:
    """Una línea con el resultado global, para la tabla del panel. Con la
    escala al lado: un 0,06 de NPMI y un 2,4 de concentración no se leen igual."""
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
        if not err and any(ev["status_ev"] == FINISHED for ev in evaluations or []):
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

model_runs = [r for r in (runs or []) if r["tipo"] == "modelo" and r["status_r"] == FINISHED]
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
         "de coherencia contra concentración ajustada y a la tabla de tópicos, para ver cuánto "
         "cambian. "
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
    """La tarjeta de la asignación: la concentración ajustada de un mensaje
    típico, con el uso, los outliers y la concentración sin ajustar debajo. La
    sin ajustar infla a los tópicos chicos (su techo es enorme), así que va de
    referencia y no de número principal.

    La ajustada y el uso no cuentan a los outliers, así que un modelo los
    puede mejorar mandándoles mensajes: por eso se muestra cuántos hay y el
    uso también sobre el total."""
    col.markdown(_group_badge("assignment_coverage"))
    coverage = (results.get("assignment_coverage") or {}).get("global") or {}
    normalized = coverage.get("lift_normalized")
    if normalized is None:
        col.metric(METRICS["lift"][0], "—", help="Método sin calcular.")
        return
    col.metric("Concentración ajustada · por mensaje", f"{normalized:.3f}",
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
                    "fuera de la concentración y del uso")
    raw = metric_summary(rows, "lift")
    if raw is not None:
        weighted = "—" if raw["weighted"] is None else f"{raw['weighted']:.3f}"
        col.caption(f"concentración · mediana {raw['median']:.3f} · media {raw['mean']:.3f} · "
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
        recalculate = status == FINISHED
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

        if ev and ev.get("results_ev") and status == FINISHED:
            with st.expander(f"Detalle de {m['name_em']}"):
                st.json(ev["results_ev"], expanded=False)

    # Cuando termina algo que estaba pendiente, lo que está fuera del fragment
    # (el resumen de arriba y las otras pestañas) tiene que enterarse: se
    # reejecuta la página entera.
    pending = {ev["id_em"] for ev in evaluations if ev["status_ev"] in (READY, RUNNING)}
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
    if ev["status_ev"] != FINISHED:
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
    """NPMI contra concentración ajustada, un punto por tópico. La ajustada y
    no la concentración sin ajustar: la de un tópico chico llega a cientos (su
    techo es enorme) y aplastaría al resto contra el piso. Esa y su techo van
    en el hover."""
    points = [r for r in rows if r["npmi"] is not None and r["lift_normalized"] is not None]
    if not points:
        return None
    df = pd.DataFrame([{
        "Tópico": _topic_name(r, words=5),
        "T": f"T{r['number']}",
        "NPMI": r["npmi"],
        "Concentración ajustada": r["lift_normalized"],
        "Concentración": r["lift"],
        "Techo de la concentración": r["lift_max"],
        "Mensajes": r["messages"] or 0,
        "Reparto entre redes": r["source_entropy"],
        "Alertas": ", ".join(ALERTS[a][0] for a in r["alerts"]) or "—",
    } for r in points])
    has_entropy = df["Reparto entre redes"].notna().any()
    fig = px.scatter(
        df, x="NPMI", y="Concentración ajustada", size="Mensajes", text="T",
        color="Reparto entre redes" if has_entropy else None,
        range_color=(0, 1),
        hover_name="Tópico",
        hover_data={"T": False, "NPMI": ":.3f", "Concentración ajustada": ":.3f", "Concentración": ":.2f",
                    "Techo de la concentración": ":.2f", "Mensajes": ":,",
                    "Reparto entre redes": ":.2f", "Alertas": True},
        size_max=40,
    )
    fig.update_traces(textposition="top center", textfont_size=10)
    fig.add_hline(y=0, line_dash="dot", line_color="#94a3b8",
                  annotation_text="concentración = azar", annotation_position="bottom right")
    fig.add_vline(x=NPMI_RANDOM, line_dash="dot", line_color="#94a3b8",
                  annotation_text="NPMI = azar", annotation_position="top left")
    fig.update_layout(height=520, margin=dict(l=10, r=10, t=30, b=10),
                      paper_bgcolor="rgba(0,0,0,0)")
    return fig


def scatter_section(rows: list[dict]):
    st.subheader(":blue[:material/scatter_plot:] Coherencia contra concentración ajustada")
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
        "Arriba a la derecha, tópicos sanos. **NPMI alta y concentración baja**: las palabras "
        "tienen sentido pero el tópico junta mensajes que no las usan (cajón de "
        "sastre). **NPMI baja y concentración alta**: pocas palabras que se repiten mucho "
        "(fórmulas, spam). Abajo a la izquierda, candidatos a descartar o fusionar. "
        "La concentración ajustada llega hasta 1 (sus palabras sólo aparecen en sus mensajes), "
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
    if flow is None or flow["status_ev"] != FINISHED or not flow.get("results_ev"):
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
        "Concentración ajustada": r["lift_normalized"],
        "Concentración": r["lift"],
        "Techo de la concentración": r["lift_max"],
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
        "Concentración ajustada": "{:.3f}",
        "Concentración": "{:.2f}",
        "Techo de la concentración": "{:.1f}",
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
            "Concentración ajustada": st.column_config.Column(
                help="Qué parte del camino entre el azar (0) y el techo de su concentración (1) "
                     "recorre: 1 es que sus palabras sólo aparecen en sus mensajes. Negativo es peor que "
                     "el azar, y en un tópico grande puede bajar de -1. Se compara entre "
                     "tópicos de distinto tamaño. No mide uso: se lee con "
                     "«Cobertura cero»."),
            "Concentración": st.column_config.Column(
                help="Cuánto usan sus mensajes sus palabras top, contra un mensaje al azar. "
                     "1 = azar. Crece cuanto más chico es el tópico: no se compara entre tópicos. "
                     "Un tópico cuyas palabras no usa ningún mensaje (o sin palabras) da 1: "
                     "su «Cobertura cero» es 100 %."),
            "Techo de la concentración": st.column_config.Column(
                help="La concentración más alta que puede tener: mensajes del run / mensajes del tópico. "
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
            "`frontend/components/calidad_topicos.py`."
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


# ── En el tiempo ──────────────────────────────────────────────────────────────
# Los gráficos muestran los tópicos de a páginas, de más a menos mensajes en
# todo el run: con muchos tópicos, todos juntos no se leen. Cuántos por página
# se escribe a mano; este es el de entrada (o todos, si son menos). 7 porque es
# lo que alcanza la paleta del ranking (`tendencias.MAX_COLORES`): con más, el
# color deja de distinguir los tópicos.
TIME_PAGE_SIZE = 7
# «Cada fila con su escala», a la derecha de la fila del título y con el texto a
# la izquierda del interruptor: `st.toggle` siempre pone el texto a la derecha.
# Cuelga de la `key` de cada interruptor (`.st-key-tiempo_escala_*`), no de
# clases internas, como el CSS de `components/ui.py`.
SCALE_TOGGLE_CSS = """<style>
[class*="st-key-tiempo_escala_"] [data-testid="stCheckbox"] { justify-content: flex-end; }
[class*="st-key-tiempo_escala_"] label { flex-direction: row-reverse; gap: .5rem; }
</style>"""


@st.cache_data(ttl=300, show_spinner="Contando los mensajes de cada tópico por día…")
def _topics_by_day(run_id: int):
    return fetch(f"/runs/{run_id}/topicos/por-dia", timeout=TIMEOUT_LARGO)


def _date_range(value) -> tuple[date | None, date | None]:
    """Lo que devuelve un `st.date_input` de rango, como `(inicio, fin)`. Con una
    sola fecha (mientras se elige la segunda), ese día; vacío, `(None, None)`.
    Igual que el muestreo de Mensajes."""
    if isinstance(value, (tuple, list)):
        if len(value) == 2:
            return value[0], value[1]
        if len(value) == 1:
            return value[0], value[0]
        return None, None
    if isinstance(value, date):
        return value, value
    return None, None


def time_section(run_id: int, imported: bool, run_key: str):
    st.subheader(":blue[:material/show_chart:] Los tópicos en el tiempo")
    if imported:
        st.info("Run importado: sus mensajes no están en esta base, así que no se puede contar "
                "cuántos tuvo cada tópico por día.", icon=":material/cloud_off:")
        return
    data, err = _topics_by_day(run_id)
    if err:
        st.warning(f"No se pudieron contar los mensajes por día: {err}")
        return
    if not data["filas"]:
        st.info("El run no tiene mensajes asignados en esta base.", icon=":material/search_off:")
        return

    numbers = topic_numbers({str(t["id_dt"]): None for t in data["topicos"]})
    names, outliers, words_by_id = {}, set(), {}
    for t in data["topicos"]:
        id_dt = str(t["id_dt"])
        words_by_id[id_dt] = [str(p[0]) for p in (t.get("keywords_dt") or []) if p]
        if t["is_outlier_dt"]:
            outliers.add(id_dt)
            names[id_dt] = f"T{numbers[id_dt]} · sin tópico"
        else:
            names[id_dt] = topic_label(numbers[id_dt], words_by_id[id_dt])
    df = pd.DataFrame(data["filas"])
    df["id_dt"] = df["id_dt"].astype(str)
    df["dia"] = pd.to_datetime(df["dia"])
    by_day = df.pivot_table(index="id_dt", columns="dia", values="messages", aggfunc="sum", fill_value=0)
    first_day, last_day = by_day.columns.min().date(), by_day.columns.max().date()
    span = (last_day - first_day).days + 1

    # «Cada fila con su escala» no va acá: hay uno junto a cada gráfico que lo usa.
    c1, c2, c_size, c_page = st.columns([1.3, 1.4, 0.8, 1.7], vertical_alignment="bottom")
    period = c1.segmented_control(
        "Agrupar por", list(tendencias.PERIODOS), format_func=tendencias.PERIODOS.get,
        default=tendencias.periodo_sugerido(span), key=f"tiempo_periodo_{run_key}",
        help=f"El run cubre {span} días. Con muchos puntos el eje no se lee: semana o mes los juntan.",
    ) or tendencias.periodo_sugerido(span)
    measure = c2.segmented_control(
        "Medir", ["Mensajes", "% del período"], default="Mensajes", key=f"tiempo_medida_{run_key}",
        help="**Mensajes**: el volumen de cada tópico. **% del período**: qué parte de los mensajes de ese "
             "día (o semana, o mes) cayó en el tópico; corrige los días con más o menos actividad, como los "
             "fines de semana.",
    ) or "Mensajes"
    # Las páginas de tópicos: «1–10», «11–20»…, con flechas para la anterior y la
    # siguiente. Para verlos todos, tantos por página como tópicos. La página va
    # en una key por tamaño: al cambiar cuántos por página se vuelve a la primera.
    total_topics = max(1, len(by_day.drop(index=list(outliers), errors="ignore")))
    per_page = int(c_size.number_input(
        "Por página", min_value=1, max_value=total_topics, value=min(TIME_PAGE_SIZE, total_topics), step=1,
        key=f"tiempo_por_pagina_{run_key}",
        help=f"Cuántos tópicos muestra cada página de los tres gráficos. Para verlos todos, {total_topics}."))
    pages = list(range(0, total_topics, per_page))
    page_key = f"tiempo_pagina_{run_key}_{per_page}"
    if st.session_state.get(page_key) not in pages:
        st.session_state[page_key] = pages[0]

    def _step_page(delta: int):
        current = st.session_state[page_key]
        st.session_state[page_key] = pages[min(max(pages.index(current) + delta, 0), len(pages) - 1)]

    current_page = st.session_state[page_key]
    # `wrap=False`: en una columna angosta, el contenedor partía la fila y dejaba
    # la flecha de la izquierda sola, arriba del selector.
    with c_page.container(horizontal=True, vertical_alignment="bottom", gap="small", wrap=False):
        st.button("", icon=":material/chevron_left:", key=f"tiempo_pagina_anterior_{run_key}",
                  help="Página anterior", on_click=_step_page, args=(-1,),
                  disabled=current_page == pages[0])
        st.selectbox(
            f"Tópicos (de {total_topics})", pages, key=page_key,
            format_func=lambda s: f"{s + 1}–{min(s + per_page, total_topics)}",
            help="Qué tópicos muestran los tres gráficos, de más a menos mensajes en todo el run.")
        st.button("", icon=":material/chevron_right:", key=f"tiempo_pagina_siguiente_{run_key}",
                  help="Página siguiente", on_click=_step_page, args=(1,),
                  disabled=current_page == pages[-1])
    page_start = st.session_state[page_key]

    grouped = tendencias.agrupar(by_day, period)
    if grouped.shape[1] < 2:
        one = "una sola" if period == "W" else "un solo"
        st.info(f"El run entra en {one} {tendencias.PERIODOS[period].lower()}: no hay tendencia que "
                "mostrar. Probá con un período más corto.", icon=":material/calendar_today:")
        return
    period_total = grouped.sum(axis=0)          # con el grupo sin tópico: todos los mensajes del período
    topics = grouped.drop(index=list(outliers), errors="ignore")
    pct = measure == "% del período"
    values = topics.div(period_total.where(period_total > 0), axis=1).fillna(0) * 100 if pct else topics
    order = list(topics.sum(axis=1).sort_values(ascending=False).index)
    labels = tendencias.etiquetas_de_periodos(grouped.columns, period)
    named = values.rename(index=names)

    # Orden de la pestaña: quién lideró, cuánto pesó cada uno, el mapa de calor
    # (clickeable) y, debajo, los mensajes de lo que se elija en él.
    unit = tendencias.PERIODOS[period].lower()
    page_ids = order[page_start:page_start + per_page]
    shown = [names[i] for i in page_ids]
    page_end = page_start + len(shown)
    # Para las keys de los gráficos: qué página se ve.
    page_tag = f"{page_start}_{page_end}"
    st.markdown("**Quién lideró en cada " + tendencias.PERIODOS[period].lower() + "**")
    rank_key = f"tiempo_rank_{run_key}"
    highlighted, chart_key = tendencias.selector_de_resaltados(shown, rank_key, f"tiempo_resaltar_{run_key}",
                                                               "tópicos")
    # Los tópicos de la página, ordenados entre sí: si el puesto fuera entre
    # todos, los que un día caen por debajo de la página se amontonaban en una
    # fila «más abajo» y perdían el nombre. El puesto entre todos va en el hover.
    st.plotly_chart(tendencias.ranking(named.loc[shown], shown, labels, pct, resaltados=highlighted,
                                       tabla_total=named),
                    width="stretch", key=chart_key, on_select="rerun", selection_mode="points")
    st.caption(
        ("El puesto de cada tópico" if len(shown) == len(topics) else
         f"El puesto de los tópicos {page_start + 1} a {page_end} del run (de más a menos mensajes en todo el "
         "run), ordenados entre ellos,")
        + f" en cada {tendencias.PERIODOS[period].lower()}: 1º es el que más mensajes tuvo. Las líneas que se "
        "cruzan son cambios de liderazgo"
        + ("" if len(shown) == len(topics) else
           f". El puesto entre los {len(topics)} tópicos del run está en el hover")
        + ". Una línea cortada es un tópico que ese período no tuvo mensajes; el nombre está a la derecha si llega "
        "al último período, y si no, en el hover. Muestra el orden, no la distancia: pasar del 3º al 2º por "
        "diez mensajes se ve igual que por mil. "
        + ("Un color por tópico." if len(shown) <= tendencias.MAX_COLORES else
           "Con tantos tópicos los colores no alcanzan: el tono dice el tamaño del tópico en todo el run (más "
           "fuerte, más grande).")
    )

    st.html(SCALE_TOGGLE_CSS)
    c_title, c_toggle = st.columns([1.5, 1], vertical_alignment="center")
    c_title.markdown("**Cuánto pesó cada tópico**")
    ridge_scale = c_toggle.toggle(
        "Cada fila con su escala", value=False, key=f"tiempo_escala_ridge_{run_key}", width="stretch",
        help="Apagado: todas las montañas en la misma escala, para comparar cuánto pesó cada tópico. "
             "Prendido: cada una llega a su propio máximo, para ver cuándo se enciende cada tópico aunque "
             "sea chico; dos filas ya no se comparan en tamaño.")
    st.plotly_chart(tendencias.ridgeline(named.loc[shown], labels, pct,
                                         escala_comun=not ridge_scale, color="blue"),
                    width="stretch", key=f"tiempo_ridge_{run_key}_{period}_{measure}_{page_tag}_{ridge_scale}")
    st.caption(
        "Una fila por tópico, de más a menos mensajes en todo el run. La altura de la montaña es el volumen "
        "del tópico en cada " + tendencias.PERIODOS[period].lower() + ": un pico es un momento en que se habló "
        "mucho de eso. " + ("Cada fila llega a su propio máximo: sirve para ver cuándo se enciende cada tópico, "
                            "pero dos filas no se comparan en tamaño." if ridge_scale else
                            "Todas las filas están en la misma escala: una fila chata es un tópico chico.")
        + (" El grupo sin tópico no se muestra." if outliers else "")
    )

    c_title, c_toggle = st.columns([1.5, 1], vertical_alignment="center")
    c_title.markdown(f"**Mensajes de cada tópico por {unit}**")
    heat_scale = c_toggle.toggle(
        "Cada fila con su escala", value=False, key=f"tiempo_escala_calor_{run_key}", width="stretch",
        help="Apagado: el color de todas las celdas en la misma escala, para comparar tópicos. Prendido: "
             "cada fila va de 0 a su propio máximo, para ver cuándo se enciende cada tópico aunque sea "
             "chico. El número de cada celda sigue siendo el real.")
    heat = named.loc[shown]
    # Un clic en una celda elige el tópico y las fechas de «Mensajes de un
    # tópico», abajo (las de ese período); otro clic en la misma celda los
    # suelta. Va antes de esos selectores, que toman su valor de acá. La clave del
    # gráfico cambia con cada clic: si no, recuerda la celda y un segundo clic en
    # ella no avisa nada. Las fechas no dependen de «Agrupar por»: se mantienen.
    pick_topic_key, dates_key = f"tiempo_topico_{run_key}", f"tiempo_fechas_{run_key}"
    st.session_state.setdefault(dates_key, ())
    # El selector de fechas no acepta días fuera del run, y un valor fuera de rango
    # en su clave rompe la pestaña hasta recargar: si quedó uno, se recorta acá,
    # antes de dibujarlo.
    saved_since, saved_until = _date_range(st.session_state.get(dates_key))
    if saved_since is not None and (saved_since < first_day or saved_until > last_day):
        st.session_state[dates_key] = (max(saved_since, first_day), min(saved_until, last_day))
    turn_key = f"tiempo_calor_vuelta_{run_key}"
    turn = st.session_state.get(turn_key, 0)
    heat_base_key = f"tiempo_calor_{run_key}_{period}_{measure}_{page_tag}_{heat_scale}"
    cell = tendencias.celda_clickeada(st.session_state.get(f"{heat_base_key}_{turn}"))
    id_by_name = {name: id_dt for id_dt, name in names.items()}
    if cell is not None and cell[0] in id_by_name:
        turn += 1
        st.session_state[turn_key] = turn
        clicked_topic = id_by_name[cell[0]]
        # La primera semana (o mes) puede empezar antes del run y la última terminar
        # después: el rango se recorta a los días del run, que son los que acepta
        # el selector de fechas.
        period_start, period_end = tendencias.rango_de_periodo(grouped.columns[cell[1]], period)
        clicked_range = (max(period_start, first_day), min(period_end, last_day))
        same = (st.session_state.get(pick_topic_key) == clicked_topic
                and _date_range(st.session_state.get(dates_key)) == clicked_range)
        st.session_state[pick_topic_key] = None if same else clicked_topic
        st.session_state[dates_key] = () if same else clicked_range
    picked_topic = st.session_state.get(pick_topic_key)
    since, until = _date_range(st.session_state.get(dates_key))
    selection = None
    if picked_topic in names:
        # Las columnas que el rango toca; sin fechas, todo el run.
        touched = [j for j, start in enumerate(grouped.columns)
                   if since is None or (tendencias.rango_de_periodo(start, period)[0] <= until
                                        and tendencias.rango_de_periodo(start, period)[1] >= since)]
        if touched:
            selection = (names[picked_topic], touched[0], touched[-1])
    st.plotly_chart(tendencias.mapa_de_calor(heat, labels, pct, totales=list(period_total),
                                             escala_por_fila=heat_scale, seleccion=selection),
                    width="stretch", key=f"{heat_base_key}_{turn}", on_select="rerun", selection_mode="points")
    # «Semana» es femenino: «de la semana», «esa semana».
    of_unit, that_unit = (f"de la {unit}", f"esa {unit}") if unit == "semana" else (f"del {unit}", f"ese {unit}")
    st.caption(
        (f"Cada celda es qué parte de los mensajes {of_unit} cayó en el tópico" if pct else
         f"Cada celda es cuántos mensajes tuvo el tópico en {that_unit}")
        + f"; vacía, ninguno. Debajo de cada fecha, el total de mensajes {of_unit} (con el grupo sin tópico). "
        + ("El color compara cada tópico consigo mismo: la celda más fuerte de cada fila es su máximo, y dos "
           "filas no se comparan por el color. El número es el real." if heat_scale else
           "Todas las filas comparten la escala de color: un tópico chico se ve apagado.")
        + (" Con tantas columnas los números no entran: pasá el mouse o abrí la tabla." if len(labels) > 24 else "")
        + " Un clic en una celda muestra sus mensajes abajo, en «Mensajes de un tópico»."
    )
    with st.expander("Ver como tabla", icon=":material/table:"):
        table = heat.copy()
        table.columns = labels
        if pct:
            # Sin columna de total: sumar porcentajes de días distintos no da nada que se lea.
            st.dataframe(table.round(2), width="stretch")
        else:
            table.insert(0, "Total", table.sum(axis=1))
            st.dataframe(table.astype(int), width="stretch",
                         column_config={c: st.column_config.NumberColumn(format="localized") for c in table.columns})
        st.caption("Un clic en una columna ordena por ella; el botón de arriba a la derecha de la tabla la "
                   "descarga en CSV.")

    # Los mensajes de un tópico entre dos fechas: lo elegido con un clic en el
    # mapa de calor (arriba) o con estos selectores. Mismo bloque que el Mapa.
    st.markdown("**Mensajes de un tópico**")
    # Más ancho que un selector común: «03 / 12 / 2022 – 03 / 12 / 2022» y el
    # ícono del calendario no entraban en un tercio de la fila.
    c_topic, c_dates, c_clear = st.columns([3, 2, 0.25], vertical_alignment="bottom")
    c_topic.selectbox(
        "Tópico", options=order, format_func=names.get, key=pick_topic_key, index=None,
        placeholder="Elegí un tópico o hacé clic en una celda del mapa de calor")
    c_dates.date_input(
        "Fechas", key=dates_key, format="DD/MM/YYYY",
        min_value=first_day, max_value=last_day,
        help="Inicio y fin, los dos incluidos. Vacío: todo el run. Un clic en una celda del mapa de calor "
             "pone las de su período.")
    # `st.date_input` no tiene una cruz para vaciarse como `st.selectbox`. Vacía
    # con un callback: el valor de un widget ya dibujado no se cambia en la misma corrida.
    c_clear.button(
        "", icon=":material/close:", type="tertiary", key=f"tiempo_fechas_limpiar_{run_key}",
        help="Limpiar las fechas: todo el run.", disabled=_date_range(st.session_state.get(dates_key))[0] is None,
        on_click=lambda: st.session_state.update({dates_key: ()}))
    picked_topic = st.session_state.get(pick_topic_key)
    since, until = _date_range(st.session_state.get(dates_key))
    if picked_topic is None:
        st.caption("Hacé clic en una celda del mapa de calor, o elegí acá un tópico y, si querés, un rango de "
                   "fechas (vacío: todo el run), para ver qué se dijo ahí.")
        return
    if since is None:
        period_text = None
    elif since == until:
        period_text = f"el {since:%d/%m/%Y}"
    else:
        period_text = f"entre el {since:%d/%m/%Y} y el {until:%d/%m/%Y}"
    _topic_messages(run_id, run_key, {"id_dt": picked_topic, "words": words_by_id.get(picked_topic, []),
                                      "messages": None},
                    prefix="tiempo", since=since, until=until, period_text=period_text)


# ── Mapa ──────────────────────────────────────────────────────────────────────
MAP_ORDERS = {"probabilidad": "Más típicos", "azar": "Al azar", "recientes": "Más recientes"}
MAP_ORDER_HELP = (
    "**Más típicos**: el score de asignación más alto (cada modelo lo mide distinto: "
    "probabilidad en BTM, fuerza de pertenencia en BERTopic). Muestran el centro del "
    "tópico y esconden lo que tiene en los bordes: miralos junto con **Al azar**."
)
MAP_COLOR_NETWORK = "network"
MAP_DEFAULT_MESSAGES = 25
# Hasta cuántos mensajes se muestran como tarjetas; con más, en una tabla.
MAP_MAX_CARDS = 200


@st.cache_data(ttl=300, show_spinner="Buscando los hilos que comparten los tópicos…")
def _map_relations(run_id: int):
    return fetch(f"/runs/{run_id}/topicos/relaciones", timeout=TIMEOUT_LARGO)


@st.cache_data(show_spinner="Acomodando las burbujas…")
def _map_layout(ids: tuple[str, ...], edges: tuple[tuple[str, str, float], ...],
                sizes: tuple[float, ...]):
    return mapa_topicos.layout(list(ids), [{"a": a, "b": b, "value": v} for a, b, v in edges],
                            sizes=dict(zip(ids, sizes)))


@st.cache_data(ttl=300, show_spinner="Trayendo los mensajes…")
def _map_messages(run_id: int, id_dt: str, n: int, order: str, sample: int,
                  since: date | None = None, until: date | None = None):
    """`sample` sólo cambia la clave del cache: «Otra muestra» pide otra al azar.
    `since` y `until`: sólo los mensajes de esos días (los dos incluidos)."""
    dates = (f"&desde={since.isoformat()}" if since else "") + (f"&hasta={until.isoformat()}" if until else "")
    return fetch(f"/runs/{run_id}/topicos/{id_dt}/mensajes?n={n}&orden={order}{dates}", timeout=60)


def _dominant_network(row: dict, flow: dict | None) -> tuple[str, float] | None:
    """La red con más mensajes del tópico y su fracción, de `source_flow`."""
    per_source = ((flow or {}).get("per_topic") or {}).get(row["id_dt"], {}).get("per_source")
    if not per_source:
        return None
    id_sm, n = max(per_source.items(), key=lambda kv: kv[1])
    name = (flow.get("detail") or {}).get("sources", {}).get(str(id_sm), str(id_sm))
    return name, n / sum(per_source.values())


def _map_hover(row: dict, network: tuple[str, float] | None, threads: int | None) -> str:
    lines = [f"<b>T{row['number']}</b> · {', '.join(row['words'][:8])}"]
    if row["messages"] is not None:
        share = f" ({row['share']:.1f} % del run)" if row["share"] is not None else ""
        lines.append(f"{numero(row['messages'])} mensajes{share}")
    extra = []
    if network:
        extra.append(f"{network[0]} {network[1]:.0%}")
    if threads is not None:
        extra.append(f"{numero(threads)} hilos")
    if extra:
        lines.append(" · ".join(extra))
    lines.append(topic_hover(row))
    return "<br>".join(lines)


def _clicked_topic(chart_key: str, ids: set[str]) -> str | None:
    """El tópico de la última burbuja clickeada, del estado del gráfico."""
    state = st.session_state.get(chart_key)
    try:
        points = state["selection"]["points"] if state else []
    except (KeyError, TypeError):
        return None
    for point in points:
        data = point.get("customdata")
        if isinstance(data, list):
            data = data[0] if data else None
        if data is not None and str(data) in ids:
            return str(data)
    return None


def _topic_messages(run_id: int, run_key: str, row: dict, prefix: str = "mapa",
                    since: date | None = None, until: date | None = None,
                    period_text: str | None = None):
    """Los mensajes crudos del tópico elegido. Lo usan el Mapa y En el tiempo,
    cada uno con su `prefix` en las keys para que sus controles no se pisen.

    `row` necesita `id_dt`, `words` y `messages` (None: lo cuenta la API). Con
    `since`/`until`, sólo los de esos días: el total lo da siempre la API y
    `period_text` («el sáb 3 dic») lo dice en el caption."""
    id_dt = row["id_dt"]
    total = None if since or until else row["messages"]
    if total is None:
        # Sin source_flow ni assignment_coverage, o con fechas: el total lo da la API.
        probe, err = _map_messages(run_id, id_dt, 1, "probabilidad", 0, since, until)
        if err:
            st.error(err)
            return
        total = probe["total"]
    if not total:
        st.info(f"El tópico no tiene mensajes {period_text or 'en esta base'}.", icon=":material/search_off:")
        return
    total = int(total)

    n_key, all_key = f"{prefix}_n_{run_key}", f"{prefix}_todos_{run_key}"
    # «Ver todos» queda puesto al cambiar de tópico: cada uno se ve entero
    # hasta que se toque «Cuántos».
    if st.session_state.get(all_key):
        st.session_state[n_key] = total
    st.session_state.setdefault(n_key, min(MAP_DEFAULT_MESSAGES, total))
    st.session_state[n_key] = min(max(int(st.session_state[n_key]), 1), total)

    c_order, c_n, c_all, c_again, c_text = st.columns([2, 1, 1, 1, 1.2], vertical_alignment="bottom")
    order = c_order.segmented_control(
        "Cuáles", options=list(MAP_ORDERS), format_func=MAP_ORDERS.get,
        default="probabilidad", required=True, key=f"{prefix}_orden_{run_key}", help=MAP_ORDER_HELP)
    n = c_n.number_input("Cuántos", min_value=1, max_value=total, step=5, key=n_key,
                         on_change=lambda: st.session_state.update({all_key: False}))
    c_all.button(f"Ver todos ({numero(total)})", icon=":material/select_all:", width="stretch",
                 key=f"{prefix}_ver_todos_{run_key}", disabled=n >= total,
                 on_click=lambda: st.session_state.update({all_key: True, n_key: total}))
    sample_key = f"{prefix}_muestra_{run_key}"
    if c_again.button("Otra muestra", icon=":material/shuffle:", width="stretch",
                      disabled=order != "azar" or n >= total, key=f"{prefix}_otra_{run_key}"):
        st.session_state[sample_key] = st.session_state.get(sample_key, 0) + 1
    show_clean = c_text.toggle(
        "Texto preprocesado", value=False, key=f"{prefix}_preprocesado_{run_key}",
        help="Prendido: el texto que vio el modelo, con las palabras del tópico marcadas. "
             "Apagado: el mensaje tal como se escribió, sin marcas: el preprocesado puede "
             "estar lematizado y sin stopwords, así que las palabras no siempre están igual.")

    data, err = _map_messages(run_id, id_dt, int(n), order,
                              st.session_state.get(sample_key, 0) if order == "azar" else 0, since, until)
    if err:
        st.error(err)
        return
    messages = data["mensajes"]
    keywords = row["words"]
    if len(messages) > MAP_MAX_CARDS:
        # Miles de tarjetas traban la página: en tabla se leen igual, y se
        # pueden ordenar, buscar (la lupa de la tabla) y descargar.
        st.caption(f"Los {numero(len(messages))} de los {numero(data['total'])} mensajes del "
                   f"tópico{' ' + period_text if period_text else ''}. Con más de {MAP_MAX_CARDS} "
                   "van en tabla: la lupa busca, un clic en "
                   "una columna ordena y una celda se abre entera con doble clic.")
        st.dataframe(
            pd.DataFrame([{
                "Mensaje": m["mensaje"],
                "Preprocesado": m.get("mensaje_limpio"),
                "Palabras del tópico": ", ".join(resaltar(m.get("mensaje_limpio") or "", keywords)[1]),
                "Score": m.get("probabilidad"),
                "Fecha": str(m["fecha"]).replace("T", " ")[:16],
                "Red": m["red_social"],
                "Foro": m["foro"],
                "Hilo": m["hilo"],
                "id_m": m["id_m"],
            } for m in messages]),
            hide_index=True, width="stretch", height=640,
            column_config={
                "Mensaje": st.column_config.TextColumn(width="large"),
                "Preprocesado": st.column_config.TextColumn(width="medium"),
                "Palabras del tópico": st.column_config.TextColumn(
                    help="Las palabras clave del tópico que aparecen en el texto preprocesado."),
                "Score": st.column_config.NumberColumn(format="%.3f"),
                "id_m": st.column_config.NumberColumn(format="%d"),
            },
        )
        return
    st.caption(f"{len(messages)} de los {numero(data['total'])} mensajes del tópico"
               f"{' ' + period_text if period_text else ''}. "
               + ("Cada uno con el texto preprocesado que vio el modelo, con las palabras clave del "
                  "tópico marcadas." if show_clean else
                  "Cada uno tal como se escribió; prendé «Texto preprocesado» para ver las palabras "
                  "del tópico marcadas.")
               + f" Arriba de cada mensaje, cuántas de las {len(keywords)} palabras del tópico "
                 "aparecen en el texto preprocesado.")
    with st.container(height=640, border=False):
        for m in messages:
            score = m.get("probabilidad")
            score_text = f" · score {score:.3f}" if score is not None else ""
            clean = m.get("mensaje_limpio")
            marked, found = resaltar(clean, keywords) if clean else ("", [])
            words_text = (f" · {len(found)} de {len(keywords)} palabras del tópico" if clean
                          else " · sin texto preprocesado")
            with st.container(border=True):
                st.caption(f"#{m['id_m']} · {m['red_social']} › {m['foro']} › {m['hilo']} · "
                           f"{str(m['fecha']).replace('T', ' ')[:16]}{score_text}{words_text}")
                if show_clean and clean:
                    # `st.html` y no Markdown: el texto va escapado y las marcas son HTML.
                    st.html(f'<div style="white-space: pre-wrap;">{marked}</div>')
                else:
                    if show_clean:
                        st.caption("Sin versión limpia con el pipeline del run: va el mensaje crudo.")
                    # `st.text`: el mensaje tal cual, sin que Markdown lo interprete.
                    st.text(str(m["mensaje"]))


def _connections_table(row: dict, rows_by_id: dict, similarity: list[dict],
                       threads: list[dict] | None, measure: str):
    """Todos los demás tópicos, con cada medida contra el elegido."""
    id_dt = row["id_dt"]
    by_other: dict[str, dict] = {other: {} for other in rows_by_id if other != id_dt}
    for e in similarity:
        if id_dt in (e["a"], e["b"]):
            other = e["b"] if e["a"] == id_dt else e["a"]
            if other in by_other:
                by_other[other].update(sim=e["value"], shared=e["shared"])
    for e in threads or []:
        if id_dt in (e["a"], e["b"]):
            other = e["b"] if e["a"] == id_dt else e["a"]
            if other in by_other:
                by_other[other].update(threads=e["threads"], jaccard=e["jaccard"])
    sort_key = {"palabras": "sim", "hilos": "threads", "hilos_rel": "jaccard"}[measure]
    ordered = sorted(by_other.items(), key=lambda kv: -(kv[1].get(sort_key) or 0))
    table = pd.DataFrame([{
        "Tópico": _topic_name(rows_by_id[other], words=5),
        "Mensajes": rows_by_id[other]["messages"],
        "Similitud": values.get("sim", 0.0),
        "Palabras compartidas": ", ".join(values.get("shared", [])),
        **({"Hilos en común": values.get("threads", 0),
            "Hilos, proporción": values.get("jaccard", 0.0)} if threads is not None else {}),
    } for other, values in ordered])
    st.dataframe(
        table, hide_index=True, width="stretch", height=360,
        column_config={
            "Mensajes": st.column_config.NumberColumn(format="localized"),
            "Similitud": st.column_config.ProgressColumn(
                format="%.3f", min_value=0, max_value=1, color="violet",
                help=mapa_topicos.MEASURE_HELP["palabras"]),
            "Palabras compartidas": st.column_config.Column(width="medium"),
            "Hilos en común": st.column_config.NumberColumn(
                format="localized", help=mapa_topicos.MEASURE_HELP["hilos"]),
            "Hilos, proporción": st.column_config.ProgressColumn(
                format="%.3f", min_value=0, max_value=1, color="violet",
                help=mapa_topicos.MEASURE_HELP["hilos_rel"]),
        },
    )
    st.caption(f"Los {len(table)} tópicos restantes, ordenados por "
               f"{mapa_topicos.MEASURES[measure].lower()}. Un 0 es que no comparten nada.")
    if measure == "hilos_rel":
        st.caption(mapa_topicos.PROPORTION_NOTE)


def map_section(rows: list[dict], results: dict[str, dict], run_id: int, imported: bool,
                run_key: str, ficha: dict | None):
    st.subheader(":violet[:material/bubble_chart:] Mapa de tópicos")
    if not rows:
        st.info(
            "El mapa usa el tamaño y las métricas de cada tópico, que salen de sus "
            "evaluaciones. Calculá al menos una en la pestaña Calidad y aparece acá.",
            icon=":material/hourglass_empty:",
        )
        return

    relations = None
    if not imported:
        relations, err_relations = _map_relations(run_id)
        if err_relations:
            st.warning(f"No se pudieron leer los hilos de los tópicos: {err_relations}")
    topics = (relations or {}).get("topicos") or (ficha or {}).get("topics") or []
    ids = [r["id_dt"] for r in rows]
    id_set = set(ids)
    rows_by_id = {r["id_dt"]: r for r in rows}

    measures = list(mapa_topicos.MEASURES) if relations else ["palabras"]
    flow = results.get(SANKEY_METHOD)
    color_options = ([MAP_COLOR_NETWORK] if flow else []) + list(METRICS) + [NO_COLOR]

    c_measure, c_color = st.columns([2, 1.3])
    measure = c_measure.segmented_control(
        "Grosor de las líneas", options=measures, format_func=mapa_topicos.MEASURES.get,
        default="palabras", required=True, key=f"mapa_medida_{run_key}",
        help=" \n\n".join(f"**{mapa_topicos.MEASURES[m]}**: {mapa_topicos.MEASURE_HELP[m]}"
                          for m in measures))
    color_by = c_color.selectbox(
        "Color de las burbujas", options=color_options,
        format_func=lambda k: ("Red con más mensajes" if k == MAP_COLOR_NETWORK
                               else "Nada" if k == NO_COLOR else METRICS[k][0]),
        key=f"mapa_color_{run_key}")
    if imported:
        st.caption("Run importado: sus mensajes no están en esta base, así que las líneas "
                   "sólo pueden ser por palabras en común y no se ven sus mensajes.")

    def name(id_dt: str) -> str:
        return _topic_name(rows_by_id[id_dt], words=3)

    similarity = [e for e in mapa_topicos.similarity_edges(topics)
                  if e["a"] in id_set and e["b"] in id_set]
    for e in similarity:
        e["hover"] = (f"{name(e['a'])}  ↔  {name(e['b'])}<br>similitud {e['value']:.3f}"
                      f"<br>comparten: {', '.join(e['shared'])}")
    threads = None
    if relations:
        threads = [e for e in mapa_topicos.thread_edges(relations, relative=False)
                   if e["a"] in id_set and e["b"] in id_set]
        for e in threads:
            e["hover"] = (f"{name(e['a'])}  ↔  {name(e['b'])}<br>{numero(e['threads'])} hilos "
                          f"en común, de {numero(e['union'])} en los que aparece alguno "
                          f"de los dos ({e['jaccard']:.0%})")
    if measure == "palabras":
        edges = similarity
    else:
        edges = [{**e, "value": e["jaccard"] if measure == "hilos_rel" else float(e["threads"])}
                 for e in threads]

    # Selección: un clic en una burbuja la elige y otro la suelta; también el
    # selector de abajo. La clave del gráfico cambia con cada clic: si no, el
    # gráfico recuerda el punto, un segundo clic en él no avisa nada y Plotly deja
    # apagado todo lo demás (también con un clic en el punto de una línea).
    pick_key = f"mapa_topico_{run_key}"
    turn_key = f"mapa_grafo_{run_key}_{measure}_vuelta"
    turn = st.session_state.get(turn_key, 0)
    chart_key = f"mapa_grafo_{run_key}_{measure}_{turn}"
    try:
        points = st.session_state[chart_key]["selection"]["points"]
    except (KeyError, TypeError):
        points = []
    if points:
        clicked = _clicked_topic(chart_key, id_set)
        turn += 1
        st.session_state[turn_key] = turn
        chart_key = f"mapa_grafo_{run_key}_{measure}_{turn}"
        if clicked:
            st.session_state[pick_key] = None if st.session_state.get(pick_key) == clicked else clicked
    if st.session_state.get(pick_key) not in id_set:
        st.session_state[pick_key] = None
    selected = st.session_state[pick_key]

    theme = color_tema()
    if color_by == MAP_COLOR_NETWORK:
        networks = (flow.get("detail") or {}).get("sources", {})
        order = {nm: i for i, nm in enumerate(networks[k] for k in sorted(networks, key=int))}
        dominant = {i: _dominant_network(rows_by_id[i], flow) for i in ids}
        colors = {i: color_red(d[0], order.get(d[0], 0)) if d else TOPIC_COLOR
                  for i, d in dominant.items()}
    else:
        dominant = {i: _dominant_network(rows_by_id[i], flow) for i in ids}
        colors = (metric_colors(rows, color_by) if color_by != NO_COLOR
                  else {i: theme["blue"] for i in ids})
    thread_counts = {str(k): v for k, v in ((relations or {}).get("hilos") or {}).items()}
    sizes = mapa_topicos.node_sizes({i: rows_by_id[i]["messages"] for i in ids})
    nodes = [{
        "id": i,
        "label": f"T{rows_by_id[i]['number']}",
        "hover": _map_hover(rows_by_id[i], dominant[i], thread_counts.get(i)),
        "size": sizes[i],
        "color": TOPIC_COLOR if rows_by_id[i]["is_outlier"] else colors[i],
    } for i in ids]

    positions = _map_layout(tuple(ids), tuple((e["a"], e["b"], round(e["value"], 6))
                                              for e in edges),
                            tuple(round(sizes[i], 2) for i in ids))
    # Leyendas arriba del gráfico, como en el Sankey.
    if color_by == MAP_COLOR_NETWORK:
        networks = (flow.get("detail") or {}).get("sources", {})
        network_ids = sorted(networks, key=int)
        st.markdown(_network_legend(networks, network_ids, network_ids), unsafe_allow_html=True)
    elif color_by != NO_COLOR:
        legend = metric_legend(rows, color_by)
        if legend is not None:
            st.markdown(_color_legend(legend), unsafe_allow_html=True)

    fig = mapa_topicos.build_map(
        nodes, positions, edges,
        edge_color=theme["violet"], highlight_color=theme["orange"], text_color=theme["text"],
        selected=selected,
    )
    st.plotly_chart(fig, width="stretch", key=chart_key, on_select="rerun",
                    selection_mode="points",
                    config={"scrollZoom": True, "displaylogo": False})

    if edges:
        top = max(e["value"] for e in edges)
        top_text = f"{top:.3f}" if measure != "hilos" else numero(int(top))
        strength = f"La más gruesa vale {top_text}; el grosor es proporcional a eso."
    else:
        strength = "Ningún par de tópicos está relacionado con esta medida."
    pairs = len(ids) * (len(ids) - 1) // 2
    st.caption(
        f"**{len(ids)} tópicos y {numero(len(edges))} líneas, todas** (de {numero(pairs)} pares "
        f"posibles; los que faltan valen 0). {strength} Las débiles quedan tenues pero no se "
        "sacan. El tamaño de cada burbuja es su cantidad de mensajes. La posición sale de "
        "una simulación de fuerzas con la medida elegida: lo muy relacionado queda cerca, "
        "pero los ejes no significan nada. Rueda para hacer zoom, arrastrar para moverse, "
        "clic en una burbuja para verla abajo, y otro clic en ella para deseleccionarla."
    )

    st.subheader(":orange[:material/article:] Tópico elegido")
    st.selectbox(
        "Tópico", options=sorted(ids, key=lambda i: rows_by_id[i]["number"]),
        format_func=lambda i: _topic_name(rows_by_id[i], words=6), key=pick_key, index=None,
        placeholder="Hacé clic en una burbuja o elegí un tópico",
        help="Para deseleccionar: otro clic en la misma burbuja, o la × de este selector.")
    if selected is None:
        return
    row = rows_by_id[selected]
    badges = [f":blue-badge[{numero(row['messages'] or 0)} mensajes]"]
    if row["share"] is not None:
        badges.append(f":blue-badge[{row['share']:.1f} % del run]")
    if selected in thread_counts:
        badges.append(f":violet-badge[{numero(thread_counts[selected])} hilos]")
    if dominant.get(selected):
        net, frac = dominant[selected]
        badges.append(f":gray-badge[{net} {frac:.0%}]")
    badges += [f":red-badge[{ALERTS[a][0]}]" for a in row["alerts"]]
    st.markdown(" ".join(badges))
    st.markdown("**Palabras:** " + (", ".join(row["words"]) or "—"))

    tab_messages, tab_links = st.tabs(["Mensajes", "Con qué se relaciona"])
    with tab_messages:
        if imported:
            st.info("Run importado: sus mensajes no están en esta base.",
                    icon=":material/move_to_inbox:")
        else:
            _topic_messages(run_id, run_key, row)
    with tab_links:
        _connections_table(row, rows_by_id, similarity, threads, measure)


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
            "Estado": {FINISHED: "terminada"}.get(ev["status_ev"], ev["status_ev"].lower()),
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
                # Los títulos de cada campo, de FIELDS (components/guia_metricas.py).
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
# `on_change="rerun"` las vuelve perezosas: Streamlit corre sólo la pestaña
# abierta (`.open`). Sin eso corría todas en cada interacción, y el Mapa y En el
# tiempo pedían sus consultas pesadas apenas se entraba a la página.
tab_quality, tab_charts, tab_topics, tab_map, tab_time, tab_setup, tab_guide, tab_compare = st.tabs([
    "Calidad", "Gráficos", "Tópicos", "Mapa", "En el tiempo", "Cómo se hizo",
    "Guía de métricas", "Comparar runs",
], key="topicos_pestana", on_change="rerun")

with tab_quality:
    if tab_quality.open:
        st.subheader(":blue[:material/monitoring:] Resumen del run")
        quality_summary(quality_rows, results)
        st.subheader(":orange[:material/fact_check:] Evaluaciones del run")
        evaluations_panel()

with tab_charts:
    if tab_charts.open:
        scatter_section(quality_rows)
        st.space("medium")
        flow_section(evaluations, rows, run_key)

with tab_topics:
    if tab_topics.open:
        topics_section(quality_rows, results)

with tab_map:
    if tab_map.open:
        map_section(quality_rows, results, run_id, imported, run_key, ficha)

with tab_time:
    if tab_time.open:
        time_section(run_id, imported, run_key)

with tab_setup:
    if tab_setup.open:
        own_run = None if imported else next((r for r in model_runs if r["id_r"] == run_id), None)
        setup_section(ficha, err_ficha, own_run, evaluations)

with tab_guide:
    if tab_guide.open:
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
