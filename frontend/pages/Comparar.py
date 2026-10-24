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

import pandas as pd
import plotly.graph_objects as go
import streamlit as st
from plotly.subplots import make_subplots

# Asegurar que components/ esté en el path cuando se corre desde pages/
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from components import comparison as cmp
from components.api import fetch
from components.grilla import agrupar, slug
from components.metric_guide import GROUPS, GUIDE
from components.sidebar import render_sidebar
from components.sources import cargar_redes, fuentes_de_params
from components.topic_quality import ALERTS, METHOD_HINTS, METRICS
from components.ui import CSS_COMUN

st.set_page_config(
    page_title="Comparar runs — uy-social",
    page_icon="📈",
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

PLOTLY_TEMPLATE = "plotly_dark"
# Paleta categórica para el fondo oscuro, validada contra daltonismo (ΔE ≥ 8
# entre vecinos) y no la de `sankey.PALETTE`, que no pasa: su verde y su
# naranja se confunden. Con todos los pares a la vista (un scatter) ni esta
# alcanza más allá de tres colores, así que en los scatters el modelo lleva
# además su símbolo.
SERIES = ["#3987e5", "#d95926", "#199e70", "#c98500", "#d55181", "#008300", "#9085e9"]
SYMBOLS = ["circle", "square", "diamond", "triangle-up", "x", "star", "hexagon"]
# Cada modelo tiene siempre el mismo color, elija quien elija qué runs: el
# color sigue al modelo, no a su posición en la selección.
MODEL_ORDER = ["BTM", "BERTopic", "ETM", "LDA", "GSDMM", "BDP", "LLM"]
INK, MUTED, GRID, PLOT_BG = "#f0efec", "#898781", "#2c2c2a", "#111111"
# Los pares que la guía de métricas pide leer juntos.
PAIRS = {
    "Coherencia contra diversidad": ("coherence_npmi", "topic_diversity"),
    "Coherencia contra lift": ("coherence_npmi", "assignment_coverage"),
    "Coherencia contra similitud": ("coherence_npmi", "topic_similarity"),
}
OTHER_PAIR = "Otro par…"
# Los otros dos gráficos se leen solos; este no.
PAIRS_GUIDE = """
Cada punto es un run, ubicado según sus valores en las dos métricas. Los ejes dicen
de qué lado es mejor cada una.

- **La línea discontinua blanca es el frente de Pareto.** Une los runs que ningún
  otro supera en las dos métricas a la vez, y son los que llevan etiqueta. Un run
  queda afuera si otro es al menos igual de bueno en las dos y mejor en una.
- **El frente no elige un ganador.** Dice entre cuáles conviene elegir, según cuánto
  pese cada métrica: uno puede tener la mejor coherencia y el otro el mejor lift.
  Si un run supera a todos, el frente es ese punto solo y no hay línea.
- **El tramo entre dos puntos del frente no significa nada en sí:** sólo los une en
  orden. Un run que cayera sobre la línea no estaría por eso en el frente.
- **Las líneas punteadas grises («azar»)** marcan lo que daría el azar en la métrica
  de ese eje, en las que lo tienen: NPMI 0 y lift 1. Diversidad y similitud no.

Para qué sirve: un run puede inflar una métrica a costa de la otra (buena coherencia
repitiendo las mismas palabras en todos los tópicos). Mirarlas juntas lo deja a la
vista; por eso los atajos son los pares que la guía de métricas pide leer juntos.
"""
NO_COLOR = "— una sola línea —"

st.markdown(CSS_COMUN, unsafe_allow_html=True)
# `CSS_COMUN` aclara `p`, `label` y `span` pero no los ítems de lista, que
# quedarían oscuros sobre el fondo: el detalle de los avisos y la guía de Pares.
# Igual que en Prompts.
st.markdown('<style>div[data-testid="stMarkdownContainer"] li { color:#cbd5e1; }</style>',
            unsafe_allow_html=True)
render_sidebar()

st.title("📈 Comparar runs")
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
    return (f"📥 {row['author_ir']} · #{row['origin_id_r_ir']} · {row.get('model_ir') or '—'} · "
            f"{row.get('desc_ir') or 'sin descripción'}")


def _metric_title(name_em: str) -> str:
    return GUIDE.get(name_em, {}).get("title", name_em)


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
        "**⚙️ Tareas** o una grilla desde **🔢 Grid search**, o importá la ficha de un run "
        "de otra persona en **🖧 Tópicos**.",
        icon="📭",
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
    help="Se suman a los de las grillas. 📥 = importado de otra base.",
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
    st.info("Elegí al menos una grilla o un run para empezar.", icon="👆")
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
                load_errors.append(f"📥 {imported_by_id[id_]['author_ir']} #{imported_by_id[id_]['origin_id_r_ir']}: {err}")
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
metric_groups = {
    group: [n for n in names if n not in DESCRIPTIVE and n in catalog]
    for group, names in GROUPS.items()
}
# Un método dado de alta después de escribir la guía.
metric_groups[OTHER_GROUP] = [n for n in catalog if n not in in_guide and n not in DESCRIPTIVE]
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
            help=f"`{name}` · {METHOD_HINTS.get(name, 'sin escala cargada')}.{nobody}",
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
        icon="⚠️",
    )
for w in notes:
    st.caption(f"ℹ️ **{w['aspect']}.** {w['message']}")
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
        st.info(f"⏳ **{ready}** en cola · **{running}** corriendo. La tabla se actualiza "
                "sola cuando terminen.", icon="⚙️")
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
counts = cmp.status_counts(compared, chosen)
if missing or outdated:
    col_missing, col_outdated, _ = st.columns([1, 1, 2])
    if missing:
        with col_missing:
            confirm("▶️ Evaluar lo que falta", missing, force=False, key="cmp_enqueue_missing",
                    note="Se encolan las que no se calcularon o quedaron con error. El "
                         "orquestador de procesamiento las toma de a una.")
    if outdated:
        with col_outdated:
            confirm("🔁 Recalcular las de versión vieja", outdated, force=True,
                    key="cmp_enqueue_outdated",
                    note="Se recalculan con el criterio actual del método y el resultado "
                         "nuevo pisa al viejo.")
if missing_imported := cmp.missing_imported(compared, chosen):
    st.caption(f"📥 A los runs importados les faltan {missing_imported} evaluación(es). "
               "Solo las puede calcular su autor, en su base.")
if counts.get("READY") or counts.get("RUNNING"):
    status_panel([run for run in compared if not run["imported"]], chosen)
if errored := counts.get("ERROR"):
    st.caption(f"❌ {errored} evaluación(es) terminaron con error. El motivo está en la "
               "pestaña Calidad de 🖧 Tópicos; «Evaluar lo que falta» las reintenta.")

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
numeric = [*metric_columns, "Tópicos"]
table[numeric] = table[numeric].astype(float)
styled = (
    table.style
    .apply(_highlight, subset=metric_columns)
    .format({**{c: "{:.4f}" for c in metric_columns}, "Tópicos": "{:.0f}"}, na_rep="—")
)
tab_table, tab_bars, tab_hyper, tab_pairs, tab_topics, tab_setup = st.tabs(
    ["📋 Tabla", "📊 Por métrica", "📈 Contra hiperparámetro", "⚖️ Pares",
     "🩺 Por tópico", "🧾 Cómo se hizo"])

with tab_table:
    st.dataframe(
        styled,
        hide_index=True,
        use_container_width=True,
        column_config={
            "Run": st.column_config.TextColumn(width="large"),
            **{_metric_title(name): st.column_config.Column(
                help=f"`{name}` · {METHOD_HINTS.get(name, 'sin escala cargada')}") for name in chosen},
        },
    )
    st.caption(
        "🟩 El mejor valor de cada métrica, según si es mejor más alto o más bajo (empates "
        "incluidos). **None** es una métrica sin evaluar y **—**, un hiperparámetro que el run "
        "no tiene."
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
        csv_row.update({
            key: cmp.value_text(run["hyperparams"][key]) if key in run["hyperparams"] else ""
            for key in all_keys
        })
        csv_rows.append(csv_row)
    st.download_button(
        "⬇️ Descargar CSV",
        data=pd.DataFrame(csv_rows).to_csv(index=False).encode("utf-8"),
        file_name=f"comparacion_{slug(chosen_grids[0]) if len(chosen_grids) == 1 else 'runs'}.csv",
        mime="text/csv",
        help="La tabla con todos los hiperparámetros y el corpus de cada run.",
    )


# ── Gráficos ──────────────────────────────────────────────────────────────────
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
    """Lo que comparten los tres: tema oscuro, grilla tenue, leyenda arriba."""
    # El fondo del dibujo va explícito: es contra el que se validó `SERIES`, y
    # así no depende de que la plantilla gane sobre el tema de Streamlit.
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


def _random_line(fig: go.Figure, name: str, axis: str = "y", **where) -> None:
    """La línea punteada del valor de azar de una métrica, si tiene."""
    if name not in cmp.RANDOM:
        return
    add = fig.add_hline if axis == "y" else fig.add_vline
    add(cmp.RANDOM[name], line_dash="dot", line_width=1, line_color=MUTED,
        annotation_text="azar", annotation_font_color=MUTED, **where)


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
        st.info("Ninguna de las métricas marcadas tiene valores en estos runs.", icon="📭")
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
    st.plotly_chart(_style(fig, 300 * rows_n + 80), use_container_width=True, theme=None)
    st.caption("La barra con borde es la mejor de cada métrica y la línea punteada, el valor "
               "que daría el azar. Cada panel tiene su propio eje: las alturas no se comparan "
               "entre paneles.")


def hyperparam_section() -> None:
    """Cada métrica contra un hiperparámetro que cambia entre los runs."""
    options = {model: keys for model, keys in by_model.items() if keys}
    if not options:
        st.info("Ningún hiperparámetro cambia entre los runs elegidos de un mismo modelo. "
                "Elegí una grilla, o runs del mismo modelo con distintos hiperparámetros.",
                icon="📭")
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
        st.info("Hacen falta al menos dos runs con valor en alguna métrica marcada.", icon="📭")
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
    st.plotly_chart(_style(fig, 340 * rows_n + 80), use_container_width=True, theme=None)
    left_out = len(runs_model) - len(points)
    st.caption("Cada punto es un run; la línea une el promedio de los runs con el mismo valor."
               + (f" {left_out} run(s) de {model} no tienen `{x_key}` y no aparecen."
                  if left_out else ""))


def pairs_section() -> None:
    """Una métrica contra otra, con el frente de Pareto."""
    available = {label: pair for label, pair in PAIRS.items() if all(n in chosen for n in pair)}
    choice = st.radio("Par", [*available, OTHER_PAIR], horizontal=True, key="cmp_pair")
    if choice == OTHER_PAIR:
        if len(chosen) < 2:
            st.info("Marcá al menos dos métricas para cruzarlas.", icon="👆")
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
                f"**{_metric_title(y_name)}**.", icon="📭")
        return
    front = cmp.pareto_front(both, x_name, y_name)
    by_key = {run["key"]: run for run in both}

    fig = go.Figure()
    if len(front) > 1:
        fig.add_trace(go.Scatter(
            x=[cmp.global_value(by_key[k], x_name) for k in front],
            y=[cmp.global_value(by_key[k], y_name) for k in front],
            mode="lines", line=dict(color=INK, width=2, dash="dash"),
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
    _random_line(fig, x_name, axis="x")
    _random_line(fig, y_name, axis="y")
    fig.update_xaxes(title_text=f"{_metric_title(x_name)} · {_direction(x_name)}")
    fig.update_yaxes(title_text=f"{_metric_title(y_name)} · {_direction(y_name)}")
    st.plotly_chart(_style(fig, 540), use_container_width=True, theme=None)
    if front:
        st.caption("Con etiqueta, los runs del frente de Pareto: ningún otro es mejor en las dos "
                   f"métricas a la vez ({', '.join(by_key[k]['short'] for k in front)})."
                   + (" Un símbolo vacío es un run importado." if any(r["imported"] for r in both)
                      else ""))
    else:
        st.caption("Alguna de las dos métricas no tiene un lado bueno: no hay frente de Pareto.")
    with st.expander("Cómo leer este gráfico"):
        st.markdown(PAIRS_GUIDE)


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
                "`source_flow` no tiene: es descriptiva.", icon="📭")
        return
    cols = min(len(keys), 3)
    rows_n = -(-len(keys) // cols)
    fig = make_subplots(rows=rows_n, cols=cols, subplot_titles=[METRICS[k][0] for k in keys],
                        vertical_spacing=0.22 / rows_n if rows_n > 1 else 0.1,
                        horizontal_spacing=0.07)
    for i, key in enumerate(keys):
        row_i, col_i = i // cols + 1, i % cols + 1
        # El lift va en escala logarítmica, como en Tópicos: los tópicos de
        # emojis llegan a 40 y aplastarían al resto. Un cero no entra en el log.
        log = key == "lift"
        for run in compared:
            topics = [r for r in rows_by_run[run["key"]]
                      if r[key] is not None and (not log or r[key] > 0)]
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
        if log:
            # Marcas en 1-2-5: las de plotly en log repiten 2..9 en cada década.
            values = [r[key] for rows in rows_by_run.values() for r in rows if r[key] and r[key] > 0]
            ticks = [m * 10 ** e for e in range(-2, 5) for m in (1, 2, 5)]
            if values:
                ticks = [t for t in ticks if min(values) / 2 <= t <= max(values) * 2]
            fig.update_yaxes(type="log", tickvals=ticks, ticktext=[f"{t:g}" for t in ticks],
                             row=row_i, col=col_i)
        if key in cmp.RANDOM_PER_TOPIC:
            fig.add_hline(cmp.RANDOM_PER_TOPIC[key], line_dash="dot", line_width=1,
                          line_color=MUTED, row=row_i, col=col_i)
    for model in sorted({run["model"] for run in compared}, key=_model_index):
        fig.add_trace(go.Box(y=[None], name=model, marker_color=SERIES[_model_index(model)],
                             showlegend=True), row=1, col=1)
    st.plotly_chart(_style(fig, 320 * rows_n + 80), use_container_width=True, theme=None)
    st.caption("Cada punto es un tópico; la caja va del primer al tercer cuartil y la raya del "
               "medio es la mediana. La línea punteada es el azar. El lift va en escala "
               "logarítmica. El grupo sin tópico no entra.")


def alerts_section() -> None:
    """Qué parte de los tópicos de cada run cae en cada alerta."""
    counts = {run["key"]: cmp.alert_counts(run) for run in compared}
    with_topics = [run for run in compared if counts[run["key"]]["topics"]]
    if not with_topics:
        st.info("Ninguno de los runs elegidos tiene evaluaciones por tópico.", icon="📭")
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
        text=text, texttemplate="%{text}", textfont=dict(color=INK, size=12),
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
    st.plotly_chart(fig, use_container_width=True, theme=None)
    st.caption("Un tópico puede tener varias alertas: las filas no suman 100 %. «Sin evaluar» es "
               "que al run le falta la evaluación que esa alerta necesita. Qué mide cada alerta "
               "está en la Guía de métricas de 🖧 Tópicos.")


def sizes_section() -> None:
    """La porción de mensajes de cada tópico, de mayor a menor, por run."""
    sizes = {run["key"]: cmp.topic_sizes(run) for run in compared}
    with_sizes = [run for run in compared if sizes[run["key"]][0]]
    if not with_sizes:
        st.info("Hace falta `source_flow` o `assignment_coverage` para saber cuántos mensajes "
                "tiene cada tópico.", icon="📭")
        return
    fig = go.Figure()
    seen: dict[str, int] = {}
    dashes = ["solid", "dash", "dot", "dashdot", "longdash", "longdashdot"]
    for run in with_sizes:
        topics, outlier = sizes[run["key"]]
        # El color es el del modelo; dos runs del mismo modelo se distinguen por
        # el trazo y por la leyenda.
        n = seen.get(run["model"], 0)
        seen[run["model"]] = n + 1
        name = run["short"] + (f" (sin tópico: {outlier:.1f} %)" if outlier else "")
        fig.add_trace(go.Scatter(
            x=list(range(1, len(topics) + 1)), y=[t["share"] for t in topics],
            mode="lines+markers", name=name,
            line=dict(color=SERIES[_model_index(run["model"])], width=2, dash=dashes[n % len(dashes)]),
            marker=dict(size=6),
            text=[_topic_label(t) for t in topics],
            hovertemplate=f"{run['label']}<br>%{{text}}<br><b>%{{y:.2f}} %</b> de los mensajes"
                          "<extra></extra>",
        ))
    fig.update_xaxes(title_text="Tópico, del más grande al más chico")
    fig.update_yaxes(title_text="% de los mensajes del run", ticksuffix=" %")
    st.plotly_chart(_style(fig, 460), use_container_width=True, theme=None)
    st.caption("Si una línea arranca muy arriba, un tópico se quedó con buena parte de los "
               "mensajes. Con K distintos las líneas tienen largos distintos. El grupo sin "
               "tópico no entra en la línea; su porción va en la leyenda.")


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
        st.info("Los runs elegidos se hicieron igual en todo lo que muestra esta tabla.", icon="🟰")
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
    st.dataframe(styled, hide_index=True, use_container_width=True,
                 height=min(38 * len(rows) + 40, 800),
                 column_config={"Grupo": st.column_config.TextColumn(width="medium"),
                                "Aspecto": st.column_config.TextColumn(width="medium")})
    st.caption("🟨 Las filas donde los runs no coinciden. Un hiperparámetro se compara entre los "
               "runs que lo tienen: «—» es que el run es de otro modelo, o de una instancia de "
               "antes de que existiera. En una evaluación, «—» es que no se calculó y un estado "
               "(READY, ERROR), que todavía no terminó bien.")


with tab_topics:
    topics_section()
with tab_setup:
    setup_section()
