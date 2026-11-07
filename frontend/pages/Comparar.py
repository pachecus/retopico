"""
Página: Comparar runs.

Pone lado a lado los runs que se eligen —una o más grillas enteras, runs
sueltos o todo junto, propios o importados— y muestra sólo las métricas
marcadas. Si algo hace que los runs no sean comparables (otro corpus, otro
pipeline, otra versión de un método), lo avisa sin impedir la comparación.

Nada se calcula acá: todo sale de la ficha de cada run y de sus `results_ev`
(ver `components/comparison.py`).
"""

import os
import sys
from html import escape

import pandas as pd
import plotly.graph_objects as go
import streamlit as st
from plotly.subplots import make_subplots

# Asegurar que components/ esté en el path cuando se corre desde pages/
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from components import comparison as cmp
from components.api import fetch
from components.colores import chart_colors, color_tema, tema
from components.comparison_guide import EXPANDER as GUIDE_EXPANDER
from components.comparison_guide import GUIDES as READING_GUIDES
from components.grilla import agrupar, slug
from components.metric_guide import GROUPS, GUIDE
from components.sidebar import render_sidebar
from components.sources import cargar_redes, fuentes_de_params
from components.topic_quality import ALERTS, METHOD_HINTS, METRICS

st.set_page_config(
    page_title="Comparar runs · ReTópico",
    page_icon="static/retopico_icono.svg",
    layout="wide",
    initial_sidebar_state="expanded",
)

# Las fichas no cambian mientras se compara: alcanza con pedirlas una vez por
# minuto, igual que `cargar_redes`.
CACHE_TTL = 60
# Los grupos de la guía que no tienen un número para comparar.
DESCRIPTIVE = {"source_flow"}
OTHER_GROUP = "Otras"
# Fondo verde y texto oscuro: se lee igual con la tabla clara o oscura. Mismo
# verde que el lado "mejor" de las escalas de `topic_quality`.
BEST_CELL_STYLE = "background-color: #93c47d; color: #0f172a; font-weight: 600"
# Las filas de «Cómo se hizo» donde los runs no coinciden.
DIFF_ROW_STYLE = "background-color: #fde68a; color: #0f172a"

# Los gráficos siguen al tema (components/colores.py). Con todos los pares a la
# vista (un scatter), más de tres colores no alcanzan para distinguir los
# modelos, así que en los scatters el modelo lleva además su símbolo.
PLOTLY_TEMPLATE = "plotly_white" if tema() == "light" else "plotly_dark"
SERIES = chart_colors()
SYMBOLS = ["circle", "square", "diamond", "triangle-up", "x", "star", "hexagon"]
# Cada modelo tiene siempre el mismo color, elija quien elija qué runs: el
# color sigue al modelo, no a su posición en la selección.
MODEL_ORDER = ["BTM", "BERTopic", "ETM", "LDA", "GSDMM", "BDP", "LLM"]
_PALETTE = color_tema()
INK, MUTED = _PALETTE["text"], _PALETTE["gray"]
# El fondo de la página (`backgroundColor` en config.toml): los puntos llevan un
# borde de este color para separarse cuando se pisan.
GRID, PLOT_BG = ("#E2DCD2", "#F7F4EE") if tema() == "light" else ("#33302C", "#1C1B1A")
# El texto de los mapas de calor: su escala es la misma en los dos temas.
HEAT_INK = "#F0EFEC"
# Las tres líneas de referencia de Pares, cada una con su color para que la
# guía las nombre por él: el frente de Pareto y el azar de cada eje. Van
# punteadas, así que no se confunden con los puntos de `SERIES`.
PARETO_LINE, RANDOM_X_LINE, RANDOM_Y_LINE = INK, _PALETTE["blue"], _PALETTE["orange"]
# Los pares que la guía de métricas pide leer juntos.
PAIRS = {
    "Coherencia contra diversidad": ("coherence_npmi", "topic_diversity"),
    "Coherencia contra lift normalizado": ("coherence_npmi", "assignment_coverage"),
    "Coherencia contra similitud": ("coherence_npmi", "topic_similarity"),
}
OTHER_PAIR = "Otro par…"
USE_COLUMN, OUTLIERS_COLUMN = "Uso con outliers", "Outliers"
NO_COLOR = "— una sola línea —"

render_sidebar()

st.title("Comparar runs")
st.markdown(
    "Elegí una o más **grillas** o **runs sueltos** —propios o importados— y las **métricas** que "
    "querés ver. Si los runs no son comparables entre sí, la página te dice por qué."
)
st.divider()


@st.cache_data(ttl=CACHE_TTL, show_spinner=False)
def load_ficha(id_r: int):
    """`(ficha, error)` de un run propio. Sin ninguna evaluación terminada la
    API no la arma (409): no es un error, el run entra con lo del listado."""
    ficha, err = fetch(f"/runs/{id_r}/exportar/ficha")
    if err and err.startswith("Error 409"):
        return None, None
    return ficha, err


@st.cache_data(ttl=CACHE_TTL, show_spinner=False)
def load_imported(id_ir: int):
    return fetch(f"/runs-importados/{id_ir}")


def _own_label(run: dict) -> str:
    return f"#{run['id_r']} · {run.get('modelo') or '—'} · {run.get('instancia') or run.get('desc_r') or '—'}"


def _imported_label(row: dict) -> str:
    return (f"importado · {row['author_ir']} · #{row['origin_id_r_ir']} · {row.get('model_ir') or '—'} · "
            f"{row.get('desc_ir') or 'sin descripción'}")


def _metric_title(name_em: str) -> str:
    if name_em in cmp.GLOBAL_FIELD:
        return METRICS[cmp.GLOBAL_FIELD[name_em]][0]
    return GUIDE.get(name_em, {}).get("title", name_em)


def _metric_hint(name_em: str) -> str:
    """Cómo leer el valor que muestra la página, que no siempre es `global.value`."""
    return METHOD_HINTS.get(cmp.GLOBAL_FIELD.get(name_em, name_em), "sin escala cargada")


# ── Datos ─────────────────────────────────────────────────────────────────────
runs, err = fetch("/runs")
if err:
    st.error(err)
    st.stop()
imported_rows, err_imported = fetch("/runs-importados")
if err_imported:
    st.warning(f"No se pudieron leer los runs importados: {err_imported}")
imported_rows = imported_rows or []

model_runs = [r for r in runs or [] if r["tipo"] == "modelo"]
finished = {r["id_r"]: r for r in model_runs if r["status_r"] == "FINISHED"}
grids = agrupar(model_runs)

# La selección son claves `(origen, id)`: un `id_r` propio y un `id_ir`
# importado pueden coincidir.
options = {(cmp.OWN, id_r): _own_label(r) for id_r, r in finished.items()}
options.update({(cmp.IMPORTED, row["id_ir"]): _imported_label(row) for row in imported_rows})

if not options:
    st.info(
        "Todavía no hay runs de modelo terminados para comparar. Encolá uno desde "
        "**Tareas** o una grilla desde **Grid search**, o importá la ficha de un run "
        "de otra persona en **Tópicos**.",
        icon=":material/inbox:",
    )
    st.stop()

# ── 1. Qué runs ───────────────────────────────────────────────────────────────
st.subheader("1. Qué runs")
# Lo que dejó elegido otra página (Tópicos, Grid search). Se aplica antes de
# dibujar los selectores: después Streamlit no deja tocar su valor.
if (preset := st.session_state.pop(cmp.PRESELECT, None)) is not None:
    st.session_state["cmp_grids"] = preset["grids"]
    st.session_state["cmp_runs"] = preset["runs"]
# Un run o una grilla que ya no está (borrado, un importado que se quitó)
# rompería el multiselect.
if "cmp_runs" in st.session_state:
    st.session_state["cmp_runs"] = [k for k in st.session_state["cmp_runs"] if k in options]
if "cmp_grids" in st.session_state:
    st.session_state["cmp_grids"] = [g for g in st.session_state["cmp_grids"] if g in grids]

col_grid, col_runs = st.columns([1, 2])
chosen_grids = col_grid.multiselect(
    "Grillas",
    options=list(grids),
    format_func=lambda g: f"{g} — {len(grids[g])} tarea(s)",
    key="cmp_grids",
    placeholder="Elegí una o más grillas",
    help="Entran todas sus tareas terminadas.",
)
loose = col_runs.multiselect(
    "Runs sueltos",
    options=list(options),
    format_func=options.get,
    key="cmp_runs",
    placeholder="Elegí uno o más runs",
    help="Se suman a los de las grillas, propios o importados de otra base.",
)

selected, left_out = [], 0
for name in chosen_grids:
    grid_runs = sorted(grids[name], key=lambda r: r["id_r"])
    done = [(cmp.OWN, r["id_r"]) for r in grid_runs if r["id_r"] in finished]
    left_out += len(grid_runs) - len(done)
    selected += [key for key in done if key not in selected]
if left_out:
    col_grid.caption(f"{left_out} tarea(s) de las grillas todavía no terminaron y no entran.")
selected += [key for key in loose if key not in selected]

if not selected:
    st.info("Elegí al menos una grilla o un run para empezar.", icon=":material/touch_app:")
    st.stop()

# Los datos de cada run, en la forma común de `comparison`.
evaluations = fetch("/evaluations")[0] or []
instances = {i["id_mi"]: i for i in fetch("/model-instances")[0] or []}
imported_by_id = {row["id_ir"]: row for row in imported_rows}
compared, load_errors = [], []
with st.spinner(f"Cargando {len(selected)} run(s)…"):
    for origin, id_ in selected:
        if origin == cmp.OWN:
            run = finished[id_]
            ficha, err = load_ficha(id_)
            if err:
                load_errors.append(f"#{id_}: {err}")
                continue
            sources = None if ficha else fuentes_de_params(run.get("params_r"), cargar_redes())
            compared.append(cmp.own_run(run, ficha, evaluations, instances.get(run["id_mi"]), sources))
        else:
            row, err = load_imported(id_)
            if err:
                load_errors.append(f"importado · {imported_by_id[id_]['author_ir']} #{imported_by_id[id_]['origin_id_r_ir']}: {err}")
                continue
            compared.append(cmp.imported_run(row))

for message in load_errors:
    st.error(f"No se pudo cargar {message}. Ese run queda afuera.")
if not compared:
    st.stop()

with_results = sum(1 for run in compared if run["results"])
imported_count = sum(1 for run in compared if run["imported"])
st.caption(
    f"**{len(compared)}** run(s) · {with_results} con evaluaciones · {imported_count} importado(s)"
)

# ── 2. Qué métricas ───────────────────────────────────────────────────────────
st.subheader("2. Qué métricas")
method_ids = {m["name_em"]: m["id_em"] for m in fetch("/evaluation-methods")[0] or []}
catalog = list(method_ids)
in_guide = {name for names in GROUPS.values() for name in names}
# Fuera: los descriptivos y las ubicaciones del mapa, que no son métricas (ver
# la pestaña Mapa).
def _is_metric(name: str) -> bool:
    return name not in DESCRIPTIVE and not cmp.is_embedding(name)


metric_groups = {
    group: [n for n in names if _is_metric(n) and n in catalog]
    for group, names in GROUPS.items()
}
# Un método dado de alta después de escribir la guía.
metric_groups[OTHER_GROUP] = [n for n in catalog if n not in in_guide and _is_metric(n)]
map_variants = [n for n in catalog if cmp.is_embedding(n)]
metric_groups = {group: names for group, names in metric_groups.items() if names}

# Lo que algún run elegido tiene, terminado o no: una en cola o con error
# también cuenta, para que siga a la vista mientras corre o hasta reintentarla.
present = {name for run in compared for name in (*run["results"], *run["status"])}
# Una casilla que nunca se tocó sigue a la selección: marcada si algún run
# elegido tiene la métrica. Si se fijara la primera vez que se dibuja, elegir
# los runs de a uno dejaría desmarcadas las que no tenía el primero. Si ningún
# run tiene evaluaciones, todas: si no, no habría nada para "Evaluar lo que falta".
touched = st.session_state.setdefault("cmp_metrics_touched", set())
chosen = []
for group, names in metric_groups.items():
    st.markdown(f"**{group}**")
    columns = st.columns(min(len(names), 5))
    for i, name in enumerate(names):
        key = f"cmp_metric_{name}"
        if name not in touched:
            st.session_state[key] = name in present or not present
        nobody = "" if name in present else " Ninguno de los runs elegidos la tiene."
        if columns[i % len(columns)].checkbox(
            _metric_title(name), key=key, on_change=touched.add, args=(name,),
            help=f"`{name}` · {_metric_hint(name)}.{nobody}",
        ):
            chosen.append(name)

# ── 3. Avisos ─────────────────────────────────────────────────────────────────
short = {run["key"]: run["short"] for run in compared}
warnings = cmp.comparability(compared, chosen)
serious = [w for w in warnings if w["level"] == cmp.WARNING]
notes = [w for w in warnings if w["level"] == cmp.INFO]
if serious:
    st.warning(
        "**Estos runs no son del todo comparables:**\n"
        + "\n".join(f"- **{w['aspect']}.** {w['message']}" for w in serious),
        icon=":material/warning:",
    )
for w in notes:
    st.caption(f"**{w['aspect']}.** {w['message']}")
if warnings:
    with st.expander("Ver detalle de los avisos"):
        for w in warnings:
            st.markdown(f"**{w['aspect']}**")
            st.markdown("\n".join(
                f"- `{group['value']}`: {', '.join(short[k] for k in group['runs'])}"
                for group in w["groups"]
            ))

# ── Evaluar lo que falta ──────────────────────────────────────────────────────
def enqueue(items: list[tuple], force: bool) -> None:
    """Encola cada `(clave, name_em)` y recarga. Un error no corta el resto:
    queda anotado para mostrarlo después del rerun."""
    errors = []
    for (_, id_r), name in items:
        _, err = fetch(f"/runs/{id_r}/evaluations", method="POST",
                       payload={"id_em": method_ids[name], "force": force})
        if err:
            errors.append(f"#{id_r} · `{name}`: {err}")
    # Lo que se recalcula pisa un resultado: la ficha cacheada quedaría vieja.
    load_ficha.clear()
    st.session_state["cmp_enqueued"] = (len(items) - len(errors), errors)
    st.rerun()


def _by_run(items: list[tuple]) -> str:
    """Lo que se va a encolar, una línea por run."""
    grouped: dict[tuple, list[str]] = {}
    for key, name in items:
        grouped.setdefault(key, []).append(f"`{name}`")
    return "\n".join(f"- **{short[key]}**: {', '.join(names)}" for key, names in grouped.items())


def confirm(label: str, items: list[tuple], force: bool, key: str, note: str) -> None:
    with st.popover(f"{label} ({len(items)})", help="Pide confirmación."):
        st.markdown(note)
        st.markdown(_by_run(items))
        if st.button(f"Encolar {len(items)}", type="primary", key=key):
            enqueue(items, force)


@st.fragment(run_every="5s")
def status_panel(tracked_runs: list[dict], methods: list[str]) -> None:
    """Cuántas de las evaluaciones elegidas siguen en cola o corriendo. Cuando
    no queda ninguna, recarga la página entera para que la tabla muestre los
    resultados nuevos.

    Todo lo que usa entra por argumento: cuando el fragment se refresca solo,
    el resto de la página no corre (ver "Lo que se refresca solo" en el README).
    """
    evaluations_now = fetch("/evaluations")[0] or []
    statuses = {(ev["id_r"], ev["name_em"]): ev["status_ev"] for ev in evaluations_now}
    counts = cmp.status_counts(tracked_runs, methods, statuses)
    ready, running = counts.get("READY", 0), counts.get("RUNNING", 0)
    if ready or running:
        st.info(f"**{ready}** en cola · **{running}** corriendo. La tabla se actualiza "
                "sola cuando terminen.", icon=":material/hourglass_empty:")
    else:
        load_ficha.clear()
        st.rerun()


if notice := st.session_state.pop("cmp_enqueued", None):
    queued, errors = notice
    if queued:
        st.success("Se encoló 1 evaluación." if queued == 1 else f"Se encolaron {queued} evaluaciones.")
    for error in errors:
        st.error(f"No se pudo encolar {error}")

missing = cmp.missing_evaluations(compared, chosen)
outdated = cmp.outdated_evaluations(warnings)
# La variante del mapa elegida también se sigue: se calcula desde su pestaña,
# que se dibuja más abajo, así que se lee de su widget.
map_variant = st.session_state.get("cmp_map_variant")
if map_variant not in map_variants:
    map_variant = map_variants[0] if map_variants else None
tracked = chosen + ([map_variant] if map_variant else [])
counts = cmp.status_counts(compared, tracked)
if missing or outdated:
    col_missing, col_outdated, _ = st.columns([1, 1, 2])
    if missing:
        with col_missing:
            confirm("Evaluar lo que falta", missing, force=False, key="cmp_enqueue_missing",
                    note="Se encolan las que no se calcularon o quedaron con error. El "
                         "orquestador de procesamiento las toma de a una.")
    if outdated:
        with col_outdated:
            confirm("Recalcular las de versión vieja", outdated, force=True,
                    key="cmp_enqueue_outdated",
                    note="Se recalculan con el criterio actual del método y el resultado "
                         "nuevo pisa al viejo.")
if missing_imported := cmp.missing_imported(compared, chosen):
    st.caption(f"A los runs importados les faltan {missing_imported} evaluación(es). "
               "Solo las puede calcular su autor, en su base.")
if counts.get("READY") or counts.get("RUNNING"):
    status_panel([run for run in compared if not run["imported"]], tracked)
if errored := counts.get("ERROR"):
    st.caption(f"{errored} evaluación(es) terminaron con error. El motivo está en la "
               "pestaña Calidad de Tópicos; «Evaluar lo que falta» las reintenta.")

# ── 4. Tabla ──────────────────────────────────────────────────────────────────
st.subheader("Resultados")
models = {run["model"] for run in compared}
varying, fixed = cmp.varying_hyperparams(compared)
by_model = cmp.varying_by_model(compared)
single_model = len(models) == 1

rows = []
for run in compared:
    row = {"Run": run["label"], "Modelo": run["model"] or "—", "Tópicos": cmp.topic_count(run)}
    if single_model:
        for key in varying:
            row[key] = cmp.value_text(run["hyperparams"].get(key)) if key in run["hyperparams"] else "—"
    else:
        own_keys = by_model[run["model"]]
        row["Hiperparámetros"] = " · ".join(
            f"{key}={cmp.value_text(run['hyperparams'].get(key))}" for key in own_keys
        ) or "—"
    for name in chosen:
        row[_metric_title(name)] = cmp.global_value(run, name)
    if "assignment_coverage" in chosen:
        use = cmp.assignment_use(run) or {}
        row[USE_COLUMN], row[OUTLIERS_COLUMN] = use.get("use"), use.get("outliers")
    rows.append(row)
table = pd.DataFrame(rows)
# Cada modelo con un solo run: no hay nada que distinga a uno de sus pares.
if "Hiperparámetros" in table and (table["Hiperparámetros"] == "—").all():
    table = table.drop(columns="Hiperparámetros")

metric_columns = [_metric_title(name) for name in chosen]
best = {_metric_title(name): {i for i, run in enumerate(compared)
                              if run["key"] in cmp.best_runs(compared, name)}
        for name in chosen}


def _highlight(column: pd.Series) -> list[str]:
    winners = best.get(column.name, set())
    return [BEST_CELL_STYLE if i in winners else "" for i in range(len(column))]


# El formato de los números va en el Styler y en una sola llamada: un segundo
# `.format()` vuelve el primero a la precisión por defecto. Las columnas van con
# `Column` y no `NumberColumn`, que pisa el formato del Styler. Una celda vacía
# se ve como "None" igual: Streamlit no usa `na_rep`. Las métricas quedan como
# números para que la tabla se pueda ordenar por ellas.
# Una columna sin ningún valor (un run sin evaluar) queda en `object` con `None`,
# y `"{:.4f}".format(None)` revienta: como float, el vacío es NaN.
# El uso y los outliers van en porcentaje y sin marcar al mejor: se leen junto al
# lift normalizado, no compiten con él.
percent_columns = [c for c in (USE_COLUMN, OUTLIERS_COLUMN) if c in table]
numeric = [*metric_columns, *percent_columns, "Tópicos"]
table[numeric] = table[numeric].astype(float)
styled = (
    table.style
    .apply(_highlight, subset=metric_columns)
    .format({**{c: "{:.4f}" for c in metric_columns},
             **{c: "{:.0%}" for c in percent_columns}, "Tópicos": "{:.0f}"}, na_rep="—")
)
# Nombres cortos: con nueve pestañas, los largos no entran en una fila.
(tab_table, tab_bars, tab_hyper, tab_pairs, tab_topics, tab_ranks,
 tab_matching, tab_map, tab_setup) = st.tabs(
    ["Tabla", "Métricas", "Hiperparámetros", "Pares", "Tópicos",
     "Posiciones", "Parejas", "Mapa", "Cómo se hizo"])

with tab_table:
    st.dataframe(
        styled,
        hide_index=True,
        width="stretch",
        column_config={
            "Run": st.column_config.TextColumn(width="large"),
            **{_metric_title(name): st.column_config.Column(
                help=f"`{name}` · {_metric_hint(name)}") for name in chosen},
            USE_COLUMN: st.column_config.Column(
                help="Mensajes que usan alguna palabra de su tópico, sobre todos los mensajes "
                     "con texto del run, outliers incluidos: el «con outliers» de la tarjeta de "
                     "Tópicos."),
            OUTLIERS_COLUMN: st.column_config.Column(
                help="Mensajes que el modelo no ubicó en ningún tópico, sobre el mismo total. "
                     "No entran en el lift normalizado global."),
        },
    )
    st.caption(
        "En verde, el mejor valor de cada métrica, según si es mejor más alto o más bajo (empates "
        "incluidos). **None** es una métrica sin evaluar, o un lift normalizado de un resultado "
        "anterior a la versión 3, y **—**, un hiperparámetro que el run no tiene."
    )
    if single_model and fixed:
        with st.expander(f"Hiperparámetros iguales en todos ({len(fixed)})"):
            st.markdown(" · ".join(f"`{k} = {cmp.value_text(v)}`" for k, v in fixed.items()))
    elif "Hiperparámetros" in table:
        st.caption(
            "Con modelos distintos los hiperparámetros no comparten claves: cada fila muestra "
            "los que cambian entre los runs de su mismo modelo. Todos están en el CSV."
        )
    elif not single_model:
        st.caption(
            "Con modelos distintos los hiperparámetros no comparten claves, y ningún modelo tiene "
            "más de un run elegido para comparar los suyos. Todos están en el CSV."
        )
    if not chosen:
        st.caption("Marcá al menos una métrica para ver sus valores.")

    # ── CSV ───────────────────────────────────────────────────────────────────
    all_keys = list(dict.fromkeys(key for run in compared for key in run["hyperparams"]))
    csv_rows = []
    for run in compared:
        origin, id_ = run["key"]
        corpus = run["corpus"]
        csv_row = {
            "origen": origin,
            "id": id_,
            "run": run["label"],
            "modelo": run["model"],
            "instancia": run["instance"],
            "grilla": run["grid"],
            "tipo": "entrenamiento" if run["is_training"] else "inferencia",
            "fecha": run["date"],
            "topicos": cmp.topic_count(run),
            "snapshot": (corpus["snapshot"] or {}).get("name"),
            "filtros": cmp.value_text(corpus["filters"]) if corpus["filters"] else "",
            "fuentes": cmp.sources_text(corpus["sources"]),
            "pipeline": corpus["pipeline"]["name"],
        }
        csv_row.update({name: cmp.global_value(run, name) for name in chosen})
        if "assignment_coverage" in chosen:
            coverage = (run["results"].get("assignment_coverage") or {}).get("global") or {}
            csv_row["lift_crudo"] = coverage.get("value")
            use = cmp.assignment_use(run) or {}
            csv_row["uso_con_outliers"], csv_row["outliers"] = use.get("use"), use.get("outliers")
        csv_row.update({
            key: cmp.value_text(run["hyperparams"][key]) if key in run["hyperparams"] else ""
            for key in all_keys
        })
        csv_rows.append(csv_row)
    st.download_button(
        "Descargar CSV",
        icon=":material/download:",
        data=pd.DataFrame(csv_rows).to_csv(index=False).encode("utf-8"),
        file_name=f"comparacion_{slug(chosen_grids[0]) if len(chosen_grids) == 1 else 'runs'}.csv",
        mime="text/csv",
        help="La tabla con todos los hiperparámetros y el corpus de cada run.",
    )


# ── Gráficos ──────────────────────────────────────────────────────────────────
def _how_to_read(key: str) -> None:
    """La guía de un gráfico, cerrada, debajo de él (ver `comparison_guide`)."""
    with st.expander(GUIDE_EXPANDER):
        st.markdown(READING_GUIDES[key])


def _model_index(model: str | None) -> int:
    """La posición fija de un modelo en `SERIES` y `SYMBOLS`. Uno que no está en
    `MODEL_ORDER` toma la que sigue, por orden alfabético, y si hubiera más
    modelos que colores se repetiría: hoy son siete."""
    others = sorted(m for m in {run["model"] for run in compared} if m and m not in MODEL_ORDER)
    order = MODEL_ORDER + others
    return (order.index(model) if model in order else len(order)) % len(SERIES)


def _direction(name: str) -> str:
    better = cmp.BETTER.get(name)
    if better is None:
        return "sin lado bueno"
    return "más es mejor" if better == "high" else "menos es mejor"


def _style(fig: go.Figure, height: int) -> go.Figure:
    """Lo que comparten los gráficos: los colores del tema, grilla tenue, leyenda
    arriba."""
    # El fondo del dibujo va explícito: así no depende de que la plantilla gane
    # sobre el tema de Streamlit.
    fig.update_layout(
        template=PLOTLY_TEMPLATE, height=height, paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor=PLOT_BG, font=dict(color=INK),
        margin=dict(l=10, r=10, t=60, b=10),
        legend=dict(orientation="h", yanchor="bottom", y=1.04, x=0, title=None),
        hoverlabel=dict(align="left"),
    )
    fig.update_xaxes(gridcolor=GRID, zeroline=False)
    fig.update_yaxes(gridcolor=GRID, zeroline=False)
    return fig


def _random_line(fig: go.Figure, name: str, axis: str = "y", color: str = MUTED,
                 width: int = 1, **where) -> None:
    """La línea punteada del valor de azar de una métrica, si tiene."""
    if name not in cmp.RANDOM:
        return
    add = fig.add_hline if axis == "y" else fig.add_vline
    add(cmp.RANDOM[name], line_dash="dot", line_width=width, line_color=color,
        annotation_text="azar", annotation_font_color=color, **where)


def _grid_of(names: list[str], axis_titles: bool = False) -> tuple[go.Figure, int, int]:
    """Una grilla de hasta 3 paneles por fila, uno por métrica. Con título en
    el eje x hace falta más aire entre filas: si no, se pisa con el título del
    panel de abajo."""
    cols = min(len(names), 3)
    rows_n = -(-len(names) // cols)
    spacing = (0.36 if axis_titles else 0.22) / rows_n if rows_n > 1 else 0.1
    fig = make_subplots(rows=rows_n, cols=cols, subplot_titles=[_metric_title(n) for n in names],
                        vertical_spacing=spacing, horizontal_spacing=0.07)
    return fig, rows_n, cols


def bars_section() -> None:
    """Un panel por métrica, cada uno con su eje: las escalas no se mezclan."""
    plotted = [name for name in chosen
               if any(cmp.global_value(run, name) is not None for run in compared)]
    if not plotted:
        st.info("Ninguna de las métricas marcadas tiene valores en estos runs.", icon=":material/inbox:")
        return
    fig, rows_n, cols = _grid_of(plotted)
    for i, name in enumerate(plotted):
        row, col = i // cols + 1, i % cols + 1
        winners = set(cmp.best_runs(compared, name))
        runs_with = [run for run in compared if cmp.global_value(run, name) is not None]
        fig.add_trace(go.Bar(
            x=[run["short"] for run in runs_with],
            y=[cmp.global_value(run, name) for run in runs_with],
            marker=dict(
                color=[SERIES[_model_index(run["model"])] for run in runs_with],
                line=dict(color=[INK if run["key"] in winners else "rgba(0,0,0,0)"
                                 for run in runs_with], width=2),
                cornerradius=4,
            ),
            customdata=[run["label"] for run in runs_with],
            hovertemplate="%{customdata}<br><b>%{y:.4f}</b><extra></extra>",
            showlegend=False,
        ), row=row, col=col)
        _random_line(fig, name, row=row, col=col)
    # La leyenda de los modelos, una sola vez para todos los paneles.
    for model in sorted({run["model"] for run in compared}, key=_model_index):
        fig.add_trace(go.Bar(x=[None], y=[None], name=model,
                             marker_color=SERIES[_model_index(model)]), row=1, col=1)
    fig.update_layout(bargap=0.25)
    st.plotly_chart(_style(fig, 300 * rows_n + 80), width="stretch", theme=None)
    st.caption("La barra con borde es la mejor de cada métrica y la línea punteada, el valor "
               "que daría el azar. Cada panel tiene su propio eje: las alturas no se comparan "
               "entre paneles.")


def hyperparam_section() -> None:
    """Cada métrica contra un hiperparámetro que cambia entre los runs."""
    options = {model: keys for model, keys in by_model.items() if keys}
    if not options:
        st.info("Ningún hiperparámetro cambia entre los runs elegidos de un mismo modelo. "
                "Elegí una grilla, o runs del mismo modelo con distintos hiperparámetros.",
                icon=":material/inbox:")
        return
    col_model, col_x, col_color = st.columns(3)
    if len(options) > 1:
        model = col_model.selectbox("Modelo", list(options), key="cmp_hp_model",
                                    help="Con modelos distintos los hiperparámetros no se comparten.")
    else:
        model = next(iter(options))
        col_model.markdown(f"**Modelo**  \n{model}")
    keys = options[model]
    runs_model = [run for run in compared if run["model"] == model]
    x_key = col_x.selectbox(
        "Hiperparámetro en el eje x", keys, key=f"cmp_hp_x_{model}",
        help="Cómo cambia cada métrica a medida que cambia este hiperparámetro.")
    # Para separar, sólo los que tienen pocos valores: más líneas que colores no se leen.
    color_keys = [k for k in keys if k != x_key and len(
        {cmp.value_text(run["hyperparams"].get(k)) for run in runs_model}) <= len(SERIES)]
    color_key = col_color.selectbox(
        "Separar en líneas por", [NO_COLOR, *color_keys], key=f"cmp_hp_color_{model}",
        help="Otro hiperparámetro: una línea, con su color, por cada valor que toma. Sirve "
             "para ver si el del eje x cambia las métricas igual con cada valor de este. "
             "Solo aparecen los que toman hasta 7 valores.")
    color_key = None if color_key == NO_COLOR else color_key

    plotted = [name for name in chosen
               if sum(1 for run in runs_model if cmp.global_value(run, name) is not None) >= 2]
    if not plotted:
        st.info("Hacen falta al menos dos runs con valor en alguna métrica marcada.", icon=":material/inbox:")
        return
    points, numeric = cmp.hyperparam_points(runs_model, x_key, color_key, plotted)
    df = pd.DataFrame(points)
    groups = sorted(df["color"].unique(), key=str) if color_key else [None]

    fig, rows_n, cols = _grid_of(plotted, axis_titles=True)
    for i, name in enumerate(plotted):
        row, col = i // cols + 1, i % cols + 1
        for g, group in enumerate(groups):
            part = df if group is None else df[df["color"] == group]
            part = part[part[name].notna()]
            if part.empty:
                continue
            color = SERIES[g % len(SERIES)]
            legend = f"{color_key} = {group}" if color_key else name
            # Una línea por el promedio de cada x y un punto por run: con dos
            # runs en el mismo x, la línea no zigzaguea entre ellos.
            mean = part.groupby("x", sort=numeric)[name].mean().reset_index()
            fig.add_trace(go.Scatter(
                x=mean["x"], y=mean[name], mode="lines", line=dict(color=color, width=2),
                name=legend, legendgroup=legend, showlegend=bool(color_key) and i == 0,
                hoverinfo="skip",
            ), row=row, col=col)
            fig.add_trace(go.Scatter(
                x=part["x"], y=part[name], mode="markers",
                marker=dict(color=color, size=10, line=dict(color=PLOT_BG, width=2)),
                name=legend, legendgroup=legend, showlegend=False,
                customdata=part[["label"]],
                hovertemplate=(f"%{{customdata[0]}}<br>{x_key} = %{{x}}"
                               "<br><b>%{y:.4f}</b><extra></extra>"),
            ), row=row, col=col)
        _random_line(fig, name, row=row, col=col)
    fig.update_xaxes(title_text=x_key, type=None if numeric else "category")
    st.plotly_chart(_style(fig, 340 * rows_n + 80), width="stretch", theme=None)
    left_out = len(runs_model) - len(points)
    st.caption("Cada punto es un run; la línea une el promedio de los runs con el mismo valor."
               + (f" {left_out} run(s) de {model} no tienen `{x_key}` y no aparecen."
                  if left_out else ""))
    _how_to_read("hyper")


def pairs_section() -> None:
    """Una métrica contra otra, con el frente de Pareto."""
    available = {label: pair for label, pair in PAIRS.items() if all(n in chosen for n in pair)}
    choice = st.radio("Par", [*available, OTHER_PAIR], horizontal=True, key="cmp_pair")
    if choice == OTHER_PAIR:
        if len(chosen) < 2:
            st.info("Marcá al menos dos métricas para cruzarlas.", icon=":material/touch_app:")
            return
        col_x, col_y = st.columns(2)
        x_name = col_x.selectbox("Eje x", chosen, format_func=_metric_title, key="cmp_pair_x")
        y_name = col_y.selectbox("Eje y", [n for n in chosen if n != x_name],
                                 format_func=_metric_title, key="cmp_pair_y")
    else:
        x_name, y_name = available[choice]
    both = [run for run in compared if cmp.global_value(run, x_name) is not None
            and cmp.global_value(run, y_name) is not None]
    if len(both) < 2:
        st.info(f"Hacen falta al menos dos runs con **{_metric_title(x_name)}** y "
                f"**{_metric_title(y_name)}**.", icon=":material/inbox:")
        return
    front = cmp.pareto_front(both, x_name, y_name)
    by_key = {run["key"]: run for run in both}

    fig = go.Figure()
    if len(front) > 1:
        fig.add_trace(go.Scatter(
            x=[cmp.global_value(by_key[k], x_name) for k in front],
            y=[cmp.global_value(by_key[k], y_name) for k in front],
            mode="lines", line=dict(color=PARETO_LINE, width=2, dash="dash"),
            name="Frente de Pareto", hoverinfo="skip",
        ))
    for model in sorted({run["model"] for run in both}, key=_model_index):
        color = SERIES[_model_index(model)]
        for imported in (False, True):
            part = [run for run in both if run["model"] == model and run["imported"] == imported]
            if not part:
                continue
            fig.add_trace(go.Scatter(
                x=[cmp.global_value(run, x_name) for run in part],
                y=[cmp.global_value(run, y_name) for run in part],
                mode="markers+text",
                # Etiqueta sólo en los del frente: en todos se pisarían.
                text=[run["short"] if run["key"] in front else "" for run in part],
                textposition="top center", textfont=dict(color=INK, size=11),
                marker=dict(color=color, size=12,
                            symbol=SYMBOLS[_model_index(model)] + ("-open" if imported else ""),
                            line=dict(color=color if imported else PLOT_BG, width=2)),
                name=f"{model} (importado)" if imported else model,
                customdata=[run["label"] for run in part],
                hovertemplate=(f"%{{customdata}}<br>{_metric_title(x_name)}: <b>%{{x:.4f}}</b>"
                               f"<br>{_metric_title(y_name)}: <b>%{{y:.4f}}</b><extra></extra>"),
            ))
    _random_line(fig, x_name, axis="x", color=RANDOM_X_LINE, width=2)
    _random_line(fig, y_name, axis="y", color=RANDOM_Y_LINE, width=2)
    fig.update_xaxes(title_text=f"{_metric_title(x_name)} · {_direction(x_name)}")
    fig.update_yaxes(title_text=f"{_metric_title(y_name)} · {_direction(y_name)}")
    st.plotly_chart(_style(fig, 540), width="stretch", theme=None)
    if front:
        st.caption("Con etiqueta, los runs del frente de Pareto: ningún otro es mejor en las dos "
                   f"métricas a la vez ({', '.join(by_key[k]['short'] for k in front)})."
                   + (" Un símbolo vacío es un run importado." if any(r["imported"] for r in both)
                      else ""))
    else:
        st.caption("Alguna de las dos métricas no tiene un lado bueno: no hay frente de Pareto.")
    _how_to_read("pairs")


with tab_bars:
    bars_section()
with tab_hyper:
    hyperparam_section()
with tab_pairs:
    pairs_section()


# ── Por tópico ────────────────────────────────────────────────────────────────
def _topic_label(row: dict) -> str:
    return f"T{row['number']} · {', '.join(row['words'][:5])}"


def distribution_section() -> None:
    """Un box plot por run y por métrica, con cada tópico como un punto."""
    keys = [cmp.PER_TOPIC[name] for name in chosen if name in cmp.PER_TOPIC]
    rows_by_run = {run["key"]: [r for r in cmp.run_topics(run) if not r["is_outlier"]]
                   for run in compared}
    keys = [k for k in keys if any(r[k] is not None for rows in rows_by_run.values() for r in rows)]
    if not keys:
        st.info("Ninguna de las métricas marcadas tiene valores por tópico en estos runs. "
                "`source_flow` no tiene: es descriptiva.", icon=":material/inbox:")
        return
    cols = min(len(keys), 3)
    rows_n = -(-len(keys) // cols)
    fig = make_subplots(rows=rows_n, cols=cols, subplot_titles=[METRICS[k][0] for k in keys],
                        vertical_spacing=0.22 / rows_n if rows_n > 1 else 0.1,
                        horizontal_spacing=0.07)
    for i, key in enumerate(keys):
        row_i, col_i = i // cols + 1, i % cols + 1
        for run in compared:
            topics = [r for r in rows_by_run[run["key"]] if r[key] is not None]
            if not topics:
                continue
            color = SERIES[_model_index(run["model"])]
            fig.add_trace(go.Box(
                y=[r[key] for r in topics], name=run["short"],
                boxpoints="all", jitter=0.4, pointpos=0,
                marker=dict(color=color, size=6, opacity=0.8), line=dict(color=color, width=2),
                fillcolor="rgba(0,0,0,0)",
                text=[_topic_label(r) for r in topics],
                hovertemplate=f"{run['label']}<br>%{{text}}<br><b>%{{y:.4f}}</b><extra></extra>",
                showlegend=False,
            ), row=row_i, col=col_i)
        if key in cmp.RANDOM_PER_TOPIC:
            fig.add_hline(cmp.RANDOM_PER_TOPIC[key], line_dash="dot", line_width=1,
                          line_color=MUTED, row=row_i, col=col_i)
    for model in sorted({run["model"] for run in compared}, key=_model_index):
        fig.add_trace(go.Box(y=[None], name=model, marker_color=SERIES[_model_index(model)],
                             showlegend=True), row=1, col=1)
    st.plotly_chart(_style(fig, 320 * rows_n + 80), width="stretch", theme=None)
    st.caption("Cada punto es un tópico; la caja va del primer al tercer cuartil y la raya del "
               "medio es la mediana. La línea punteada es el azar. El grupo sin tópico no entra.")
    _how_to_read("distribution")


def alerts_section() -> None:
    """Qué parte de los tópicos de cada run cae en cada alerta."""
    counts = {run["key"]: cmp.alert_counts(run) for run in compared}
    with_topics = [run for run in compared if counts[run["key"]]["topics"]]
    if not with_topics:
        st.info("Ninguno de los runs elegidos tiene evaluaciones por tópico.", icon=":material/inbox:")
        return
    columns = [*ALERTS, "any"]
    labels = [ALERTS[a][0] for a in ALERTS] + ["Con alguna"]
    z, text = [], []
    for run in with_topics:
        c = counts[run["key"]]
        z.append([None if c[a] is None else 100 * c[a] / c["topics"] for a in columns])
        text.append(["sin evaluar" if c[a] is None else f"{100 * c[a] / c['topics']:.0f}% ({c[a]})"
                     for a in columns])
    fig = go.Figure(go.Heatmap(
        z=z, x=labels, y=[run["short"] for run in with_topics],
        text=text, texttemplate="%{text}", textfont=dict(color=HEAT_INK, size=12),
        customdata=[[run["label"]] * len(columns) for run in with_topics],
        hovertemplate="%{customdata}<br>%{x}: %{text}<extra></extra>",
        # Una sola tinta, de oscura (pocos) a clara (muchos): es una cantidad.
        colorscale=[[0, "#1d2b3e"], [1, "#2a78d6"]], zmin=0, zmax=100,
        colorbar=dict(title="% de tópicos", ticksuffix="%"), xgap=2, ygap=2,
    ))
    fig.update_yaxes(autorange="reversed", type="category")
    fig = _style(fig, 60 * len(with_topics) + 160)
    fig.update_xaxes(side="top", showgrid=False)
    fig.update_yaxes(showgrid=False)
    st.plotly_chart(fig, width="stretch", theme=None)
    st.caption("Un tópico puede tener varias alertas: las filas no suman 100 %. «Sin evaluar» es "
               "que al run le falta la evaluación que esa alerta necesita. Qué mide cada alerta "
               "está en la Guía de métricas de Tópicos.")
    _how_to_read("alerts")


def sizes_section() -> None:
    """La porción de mensajes de cada tópico, de mayor a menor, por run."""
    sizes = {run["key"]: cmp.topic_sizes(run) for run in compared}
    with_sizes = [run for run in compared if sizes[run["key"]][0]]
    if not with_sizes:
        st.info("Hace falta `source_flow` o `assignment_coverage` para saber cuántos mensajes "
                "tiene cada tópico.", icon=":material/inbox:")
        return
    fig = go.Figure()
    dashes = ["solid", "dash", "dot", "dashdot", "longdash", "longdashdot"]
    for run in with_sizes:
        topics, outlier = sizes[run["key"]]
        # Un color por run, no por modelo: los runs de una grilla son todos del
        # mismo y con el trazo solo no se distinguían. El color sale del lugar
        # del run entre los comparados; el trazo cambia recién cuando se acaban
        # los colores.
        i = compared.index(run)
        name = run["short"] + (f" (sin tópico: {outlier:.1f} %)" if outlier else "")
        fig.add_trace(go.Scatter(
            x=list(range(1, len(topics) + 1)), y=[t["share"] for t in topics],
            mode="lines+markers", name=name,
            line=dict(color=SERIES[i % len(SERIES)], width=2,
                      dash=dashes[i // len(SERIES) % len(dashes)]),
            marker=dict(size=6),
            text=[_topic_label(t) for t in topics],
            # La cantidad va junto al %: en los tópicos chicos el % redondea a
            # 0.00 y no dice si están vacíos o tienen unos pocos mensajes.
            customdata=[t["messages"] for t in topics],
            hovertemplate=f"{run['label']}<br>%{{text}}<br><b>%{{customdata:,}} mensajes</b> "
                          "(%{y:.2f} % del run)<extra></extra>",
        ))
    fig.update_xaxes(title_text="Puesto del tópico, del más grande al más chico")
    fig.update_yaxes(title_text="% de los mensajes del run", ticksuffix=" %")
    st.plotly_chart(_style(fig, 460), width="stretch", theme=None)
    _how_to_read("sizes")


def topics_section() -> None:
    st.markdown("**Distribución por tópico**")
    distribution_section()
    st.markdown("**Alertas por run**")
    alerts_section()
    st.markdown("**Tamaño de los tópicos**")
    sizes_section()


# ── Cómo se hizo ──────────────────────────────────────────────────────────────
def setup_section() -> None:
    rows = cmp.setup_rows(compared)
    only_diff = st.toggle("Solo lo que cambia", key="cmp_setup_diff")
    if only_diff:
        rows = [row for row in rows if row["differs"]]
    if not rows:
        st.info("Los runs elegidos se hicieron igual en todo lo que muestra esta tabla.", icon=":material/check:")
        return
    # Las columnas van por la etiqueta corta; dos importados de la misma persona
    # con el mismo id de origen se distinguen por el orden.
    headers, used = [], set()
    for run in compared:
        header = run["short"]
        while header in used:
            header += "·"
        used.add(header)
        headers.append(header)
    df = pd.DataFrame([{"Grupo": row["group"], "Aspecto": row["aspect"],
                        **{h: row["values"][run["key"]] for h, run in zip(headers, compared)}}
                       for row in rows])
    differs = [row["differs"] for row in rows]
    styled = df.style.apply(
        lambda r: [DIFF_ROW_STYLE if differs[r.name] else ""] * len(r), axis=1)
    st.dataframe(styled, hide_index=True, width="stretch",
                 height=min(38 * len(rows) + 40, 800),
                 column_config={"Grupo": st.column_config.TextColumn(width="medium"),
                                "Aspecto": st.column_config.TextColumn(width="medium")})
    st.caption("En amarillo, las filas donde los runs no coinciden. Un hiperparámetro se compara entre los "
               "runs que lo tienen: «—» es que el run es de otro modelo, o de una instancia de "
               "antes de que existiera. En una evaluación, «—» es que no se calculó y un estado "
               "(READY, ERROR), que todavía no terminó bien.")


with tab_topics:
    topics_section()
with tab_setup:
    setup_section()


# ── Posiciones ────────────────────────────────────────────────────────────────
# Una sola tinta: más clara, más (más puesto, más similitud, mejor valor). La
# punta clara no llega a ser pálida: `HEAT_INK` se tiene que leer en todas las celdas.
SCALE_UP = [[0, "#1d2b3e"], [1, "#3F78B8"]]
# La misma al revés, para los puestos: el 1.º es el más claro.
RANK_SCALE = [[0, "#3F78B8"], [1, "#1d2b3e"]]


def ranks_section() -> None:
    """En qué puesto queda cada run en cada métrica, con el mejor arriba."""
    methods = [name for name in chosen if cmp.BETTER.get(name)]
    table = cmp.ranks(compared, methods)
    ranked = [run for run in compared if table[run["key"]]]
    if len(ranked) < 2 or not methods:
        st.info("Hacen falta al menos dos runs con valor en alguna métrica marcada que tenga "
                "un lado bueno.", icon=":material/inbox:")
        return
    mean = {run["key"]: sum(table[run["key"]].values()) / len(table[run["key"]]) for run in ranked}
    ranked.sort(key=lambda run: mean[run["key"]])
    columns = [_metric_title(name) for name in methods] + ["Puesto medio"]
    z, text = [], []
    for run in ranked:
        row_z, row_text = [], []
        for name in methods:
            rank = table[run["key"]].get(name)
            row_z.append(rank)
            row_text.append("—" if rank is None else f"{rank}.º · {cmp.global_value(run, name):.4f}")
        row_z.append(mean[run["key"]])
        row_text.append(f"{mean[run['key']]:.1f}")
        z.append(row_z)
        text.append(row_text)
    fig = go.Figure(go.Heatmap(
        z=z, x=columns, y=[run["short"] for run in ranked], text=text, texttemplate="%{text}",
        textfont=dict(color=HEAT_INK, size=12), colorscale=RANK_SCALE, zmin=1, zmax=len(ranked),
        customdata=[[run["label"]] * len(columns) for run in ranked],
        hovertemplate="%{customdata}<br>%{x}: %{text}<extra></extra>",
        colorbar=dict(title="Puesto", tickvals=[1, len(ranked)], ticktext=["1.º", f"{len(ranked)}.º"]),
        xgap=2, ygap=2,
    ))
    fig.update_yaxes(autorange="reversed", type="category")
    fig = _style(fig, 56 * len(ranked) + 160)
    fig.update_xaxes(side="top", showgrid=False)
    fig.update_yaxes(showgrid=False)
    st.plotly_chart(fig, width="stretch", theme=None)
    st.caption("El 1.º es el mejor de cada métrica, sea de «más es mejor» o de «menos es mejor». "
               "Los empates comparten puesto. Las filas van por puesto medio. Las métricas sin "
               "un lado bueno no entran.")
    _how_to_read("ranks")


# ── Paralelas ─────────────────────────────────────────────────────────────────
# Nombres cortos para los ejes: los títulos de la guía no entran uno al lado del
# otro.
AXIS_TITLES = {
    "coherence_npmi": "NPMI",
    "coherence_cv": "C_V",
    "coherence_npmi_weighted": "NPMI pond.",
    "topic_diversity": "Diversidad",
    "topic_similarity": "Similitud",
    "assignment_coverage": "Lift norm.",
}


def _discrete_scale(colors: list[str]) -> list[list]:
    """Una escala de colores en escalones, uno por línea: `Parcoords` sólo
    colorea por un número, así que la línea `i` lleva `color=i` y cae en su
    escalón."""
    n = len(colors)
    if n == 1:
        return [[0, colors[0]], [1, colors[0]]]
    scale = []
    for i, color in enumerate(colors):
        scale += [[i / n, color], [(i + 1) / n, color]]
    return scale


def parallel_section() -> None:
    """Un eje por métrica y una línea por run, cada uno con su color; se elige
    qué runs ver y se filtra arrastrando sobre un eje."""
    metrics = [name for name in chosen
               if any(cmp.global_value(run, name) is not None for run in compared)]
    complete = [run for run in compared
                if all(cmp.global_value(run, name) is not None for name in metrics)]
    if len(metrics) < 2 or len(complete) < 2:
        st.info("Hacen falta al menos dos métricas marcadas y dos runs que tengan las dos.",
                icon=":material/inbox:")
        return
    # El color sale del lugar del run entre todos los que entran, no entre los
    # que se ven: así no cambia al esconder otro.
    colors = {run["key"]: SERIES[i % len(SERIES)] for i, run in enumerate(complete)}
    by_key = {run["key"]: run for run in complete}
    shown_keys = st.multiselect(
        "Runs en el gráfico", list(by_key), default=list(by_key),
        format_func=lambda k: by_key[k]["label"], key="cmp_parallel_runs",
        help="Sacá los que no quieras ver; el color de cada run no cambia.")
    shown = [by_key[k] for k in by_key if k in shown_keys]
    if not shown:
        st.info("Elegí al menos un run para el gráfico.", icon=":material/touch_app:")
        return

    dims = [dict(label="Run", values=list(range(len(shown))),
                 tickvals=list(range(len(shown))),
                 ticktext=[run["short"] for run in shown])]
    # Con un solo modelo, los hiperparámetros numéricos que cambian van antes:
    # así se sigue una combinación de la grilla hasta sus resultados.
    if single_model:
        for key in cmp.varying_hyperparams(complete)[0]:
            values = [run["hyperparams"].get(key) for run in shown]
            if all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in values):
                dims.append(dict(label=key, values=values))
    for name in metrics:
        # La escala de cada eje, con todos los runs: no salta al esconder uno.
        everyone = [cmp.global_value(run, name) for run in complete]
        low, high = min(everyone), max(everyone)
        pad = (high - low) * 0.05 or abs(high) * 0.05 or 0.01
        inverted = cmp.BETTER.get(name) == "low"
        # Lo mejor arriba en todos los ejes: los de "menos es mejor", al revés.
        dims.append(dict(
            label=AXIS_TITLES.get(name, name) + (" ↓" if inverted else ""),
            values=[cmp.global_value(run, name) for run in shown],
            range=[high + pad, low - pad] if inverted else [low - pad, high + pad],
        ))
    fig = go.Figure(go.Parcoords(
        line=dict(color=list(range(len(shown))), cmin=0, cmax=max(len(shown) - 1, 1),
                  colorscale=_discrete_scale([colors[run["key"]] for run in shown])),
        dimensions=dims,
        labelfont=dict(color=INK, size=12), tickfont=dict(color=INK, size=10),
        rangefont=dict(color=MUTED, size=10),
    ))
    fig = _style(fig, 540)
    fig.update_layout(margin=dict(l=60, r=40, t=80, b=30))
    # La leyenda va aparte: `Parcoords` no tiene.
    st.markdown(" ".join(
        f'<span style="white-space:nowrap;margin-right:14px">'
        f'<span style="display:inline-block;width:12px;height:12px;border-radius:2px;'
        f'background:{colors[run["key"]]};vertical-align:middle;margin-right:5px"></span>'
        f'{escape(run["label"])}</span>' for run in shown), unsafe_allow_html=True)
    st.plotly_chart(fig, width="stretch", theme=None)
    left_out = len(compared) - len(complete)
    st.caption("Cada línea es un run, con su color. En todos los ejes lo mejor queda arriba; los "
               "marcados con ↓ son de «menos es mejor» y van dados vuelta. Arrastrá sobre un eje "
               "para quedarte con las líneas que pasan por ese tramo; tocá el tramo para sacar "
               "el filtro."
               + (f" {left_out} run(s) no tienen todas las métricas marcadas y no aparecen."
                  if left_out else ""))
    _how_to_read("parallel")


# ── Parejas de tópicos ────────────────────────────────────────────────────────
MATRIX_LIMIT = 60
WORDS_BASIS = "Palabras y sus pesos"


def matching_section() -> None:
    """Cómo se corresponden los tópicos de dos runs."""
    candidates = [run for run in compared if run["topics"]]
    if len(candidates) < 2:
        st.info("Hacen falta al menos dos runs con tópicos en su ficha.", icon=":material/inbox:")
        return
    by_key = {run["key"]: run for run in candidates}
    keys = list(by_key)
    col_a, col_b, col_basis = st.columns([1, 1, 1])
    key_a = col_a.selectbox("Run A", keys, format_func=lambda k: by_key[k]["label"], key="cmp_match_a")
    rest = [k for k in keys if k != key_a]
    key_b = col_b.selectbox("Run B", rest, format_func=lambda k: by_key[k]["label"], key="cmp_match_b")
    run_a, run_b = by_key[key_a], by_key[key_b]
    shared_variants = [v for v in map_variants if v in run_a["results"] and v in run_b["results"]]
    basis = col_basis.selectbox(
        "Similitud por", [WORDS_BASIS, *shared_variants],
        format_func=lambda b: b if b == WORDS_BASIS else _metric_title(b), key="cmp_match_basis",
        help="Palabras: cuánto coinciden sus 10 palabras principales. Ubicación: qué tan cerca "
             "quedan sus palabras en un modelo de lenguaje, aunque sean distintas. Aparecen las "
             "ubicaciones que tienen calculadas los dos runs. Detalle en «Cómo leer este "
             "gráfico».")
    result = cmp.topic_matching(run_a, run_b, None if basis == WORDS_BASIS else basis)
    if not result["a"] or not result["b"]:
        st.info("Alguno de los dos runs no tiene tópicos para comparar.", icon=":material/inbox:")
        return

    threshold = cmp.PAIR_THRESHOLD
    with_pair_a = sum(1 for p in result["pairs_a"] if p["value"] >= threshold)
    with_pair_b = sum(1 for p in result["pairs_b"] if p["value"] >= threshold)
    c1, c2, c3 = st.columns(3)
    c1.metric("Parejas mutuas", f"{len(result['mutual'])} de {min(len(result['a']), len(result['b']))}",
              help="Un tópico de A y uno de B que son, cada uno, el más parecido del otro, con "
                   f"similitud de al menos {threshold:g}.")
    c2.metric(f"De A ({run_a['short']}) con pareja en B", f"{with_pair_a} de {len(result['a'])}")
    c3.metric(f"De B ({run_b['short']}) con pareja en A", f"{with_pair_b} de {len(result['b'])}")

    rows_a, rows_b = result["a"][:MATRIX_LIMIT], result["b"][:MATRIX_LIMIT]
    matrix = [row[:MATRIX_LIMIT] for row in result["matrix"][:MATRIX_LIMIT]]
    fig = go.Figure(go.Heatmap(
        z=matrix, x=[f"T{r['number']}" for r in rows_b], y=[f"T{r['number']}" for r in rows_a],
        customdata=[[[_topic_label(ra), _topic_label(rb)] for rb in rows_b] for ra in rows_a],
        hovertemplate=(f"A {run_a['short']}: %{{customdata[0]}}<br>B {run_b['short']}: "
                       "%{customdata[1]}<br>similitud <b>%{z:.3f}</b><extra></extra>"),
        colorscale=SCALE_UP, zmin=0, zmax=1, colorbar=dict(title="Similitud"),
        xgap=1, ygap=1,
    ))
    fig.update_yaxes(autorange="reversed", type="category", title_text=f"A · {run_a['short']}")
    fig.update_xaxes(type="category", title_text=f"B · {run_b['short']}", side="top")
    fig = _style(fig, min(18 * len(rows_a) + 220, 1100))
    fig.update_xaxes(showgrid=False)
    fig.update_yaxes(showgrid=False)
    st.plotly_chart(fig, width="stretch", theme=None)
    truncated = len(result["a"]) > MATRIX_LIMIT or len(result["b"]) > MATRIX_LIMIT
    st.caption("Filas: los tópicos de A, del más grande al más chico. Columnas: los de B, ordenados "
               "para que cada pareja quede cerca de la diagonal. Más claro, más parecidos."
               + (f" El mapa muestra los {MATRIX_LIMIT} primeros de cada lado; la tabla, todos."
                  if truncated else ""))

    mutual = {(p["topic"]["id_dt"], p["match"]["id_dt"]) for p in result["mutual"]}
    st.markdown(f"**La pareja de cada tópico de A** ({run_a['short']}) **en B** ({run_b['short']})")
    st.dataframe(pd.DataFrame([{
        "Tópico de A": _topic_label(p["topic"]),
        "% de A": p["topic"]["share"],
        "Más parecido en B": _topic_label(p["match"]),
        "Similitud": p["value"],
        "Pareja": ("mutua" if (p["topic"]["id_dt"], p["match"]["id_dt"]) in mutual
                   else "sí" if p["value"] >= threshold else "sin pareja"),
        "Palabras en común": ", ".join(p["shared"]),
    } for p in result["pairs_a"]]), hide_index=True, width="stretch",
        # Tres decimales: con dos, un 0.4997 se ve 0.50 al lado de «sin pareja».
        column_config={"Similitud": st.column_config.NumberColumn(format="%.3f"),
                       "% de A": st.column_config.NumberColumn(format="%.1f %%")})
    st.caption(f"«Sin pareja»: el más parecido no llega a {threshold:g}, el mismo umbral que la "
               "alerta «Parecido a otro». «Sí» sin «mutua»: el de B se parece más a otro tópico "
               "de A; pasa cuando varios tópicos de A son casi iguales entre sí. El grupo sin "
               "tópico no entra.")
    _how_to_read("matching")


# ── Mapa de tópicos ───────────────────────────────────────────────────────────
# En el mapa el color es el del run, no el del modelo: lo que importa es
# separar los runs, y el color se distingue mejor que el símbolo. El símbolo es
# el del modelo, como en Pares. Los que entran en `Scatter3d`.
MAP_SYMBOLS = ["circle", "square", "diamond", "cross", "x"]
# Los que tienen versión vacía en `Scatter3d`.
MAP_OPEN = {"circle", "square", "diamond"}


def map_section() -> None:
    """Los tópicos de todos los runs elegidos en un mismo espacio."""
    if not map_variants:
        st.info("No hay ninguna ubicación de tópicos en el catálogo de evaluaciones. Ver «Alta "
                "en el catálogo» en el README de `lib/evaluation`.", icon=":material/inbox:")
        return
    variant = st.selectbox("Modelo de embeddings", map_variants, format_func=_metric_title,
                           key="cmp_map_variant",
                           help="Cada uno ubica los tópicos en su propio espacio: los de "
                                "variantes distintas no se mezclan. Lo calculado con uno queda "
                                "guardado al pasar a otro.")
    to_compute = cmp.missing_evaluations(compared, [variant])
    imported_missing = cmp.missing_imported(compared, [variant])
    if to_compute:
        confirm("Calcular el mapa", to_compute, force=False, key="cmp_enqueue_map",
                note=f"Se ubican los tópicos de estos runs con {_metric_title(variant)}. La "
                     "primera vez que se usa un modelo, el orquestador lo descarga.")
    if imported_missing:
        st.caption(f"{imported_missing} run(s) importado(s) no tienen esta ubicación: solo la "
                   "puede calcular su autor, en su base.")

    with_map = [run for run in compared if variant in run["results"]]
    points = cmp.embedding_points(with_map, variant)
    if len(points) < 4:
        st.info("Hacen falta al menos cuatro tópicos ubicados para armar el mapa. Calculalo con "
                "el botón de arriba.", icon=":material/map:")
        return
    view = st.radio("Vista", ["3D", "2D"], horizontal=True, key="cmp_map_view")
    dims = 3 if view == "3D" else 2
    coords, variance = cmp.project([p["vector"] for p in points], dims)

    by_run: dict[tuple, list[int]] = {}
    for i, point in enumerate(points):
        by_run.setdefault(point["key"], []).append(i)
    runs_by_key = {run["key"]: run for run in with_map}
    fig = go.Figure()
    for n, (key, indexes) in enumerate(by_run.items()):
        run = runs_by_key[key]
        rows = [points[i]["row"] for i in indexes]
        # Pasados los siete colores se repiten, con el símbolo vacío para que
        # dos runs no queden iguales.
        symbol = MAP_SYMBOLS[_model_index(run["model"]) % len(MAP_SYMBOLS)]
        if n >= len(SERIES) and symbol in MAP_OPEN:
            symbol += "-open"
        common = dict(
            mode="markers", name=f"{run['short']} · {run['model']}",
            text=[f"{run['label']}<br>{_topic_label(r)}"
                  + (f"<br>{r['share']:.1f} % de los mensajes" if r["share"] is not None else "")
                  for r in rows],
            hovertemplate="%{text}<extra></extra>",
        )
        marker = dict(
            color=SERIES[n % len(SERIES)],
            symbol=symbol,
            # El tamaño, por la porción de mensajes: un tópico grande se ve grande.
            size=[min(6 + 3 * (r["share"] or 1) ** 0.5, 26) for r in rows],
            line=dict(color=PLOT_BG, width=1), opacity=0.9,
        )
        axes = [[coords[i][d] for i in indexes] for d in range(dims)]
        if dims == 3:
            fig.add_trace(go.Scatter3d(x=axes[0], y=axes[1], z=axes[2], marker=marker, **common))
        else:
            fig.add_trace(go.Scatter(x=axes[0], y=axes[1], marker=marker, **common))
    titles = [f"Eje {d + 1} ({100 * variance[d]:.0f} %)" for d in range(dims)]
    fig = _style(fig, 660)
    if dims == 3:
        axis = dict(backgroundcolor=PLOT_BG, gridcolor=GRID, zeroline=False,
                    color=INK, showbackground=True)
        fig.update_layout(scene=dict(xaxis=dict(title=titles[0], **axis),
                                     yaxis=dict(title=titles[1], **axis),
                                     zaxis=dict(title=titles[2], **axis)))
    else:
        fig.update_xaxes(title_text=titles[0])
        fig.update_yaxes(title_text=titles[1])
    st.plotly_chart(fig, width="stretch", theme=None)
    st.caption(
        f"Cada punto es un tópico: el color es su run, el símbolo su modelo y el tamaño su "
        f"porción de mensajes. "
        f"Dos tópicos cerca hablan de lo mismo, aunque sean de modelos distintos. Los "
        f"{dims} ejes juntan el {100 * sum(variance):.0f} % de la varianza: el resto se pierde "
        "al aplanar. Las posiciones dependen de qué runs se eligieron: si cambia la selección, "
        "cambia el mapa. No es una métrica: no dice qué run es mejor."
    )
    _how_to_read("map")


# Debajo de la tabla y del CSV: va acá y no en el bloque de la pestaña porque
# ese corre antes de que se defina `parallel_section`.
with tab_table:
    st.markdown("**Todas las métricas a la vez**")
    parallel_section()
with tab_ranks:
    ranks_section()
with tab_matching:
    matching_section()
with tab_map:
    map_section()
