"""
Página: Comparar runs.

Pone lado a lado los runs que se eligen —una grilla entera, runs sueltos o
los dos, propios o importados— y muestra sólo las métricas marcadas. Si algo
hace que los runs no sean comparables (otro corpus, otro pipeline, otra versión
de un método), lo avisa sin impedir la comparación.

Nada se calcula acá: todo sale de la ficha de cada run y de sus `results_ev`
(ver `components/comparison.py`).
"""

import os
import sys

import pandas as pd
import streamlit as st

# Asegurar que components/ esté en el path cuando se corre desde pages/
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from components import comparison as cmp
from components.api import fetch
from components.grilla import agrupar, slug
from components.metric_guide import GROUPS, GUIDE
from components.sidebar import render_sidebar
from components.sources import cargar_redes, fuentes_de_params
from components.topic_quality import METHOD_HINTS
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
NO_GRID = "— ninguna —"
# Los grupos de la guía que no tienen un número para comparar.
DESCRIPTIVE = {"source_flow"}
OTHER_GROUP = "Otras"
# Fondo verde y texto oscuro: se lee igual con la tabla clara o oscura. Mismo
# verde que el lado "mejor" de las escalas de `topic_quality`.
BEST_CELL_STYLE = "background-color: #93c47d; color: #0f172a; font-weight: 600"

st.markdown(CSS_COMUN, unsafe_allow_html=True)
render_sidebar()

st.title("📈 Comparar runs")
st.markdown(
    "Elegí una **grilla** o **runs sueltos** —propios o importados— y las **métricas** que "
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
# Un run que ya no está (borrado, un importado que se quitó) rompería el multiselect.
if "cmp_runs" in st.session_state:
    st.session_state["cmp_runs"] = [k for k in st.session_state["cmp_runs"] if k in options]
if st.session_state.get("cmp_grid") not in [NO_GRID, *grids]:
    st.session_state.pop("cmp_grid", None)

col_grid, col_runs = st.columns([1, 2])
grid = col_grid.selectbox(
    "Grilla",
    options=[NO_GRID, *grids],
    format_func=lambda g: g if g == NO_GRID else f"{g} — {len(grids[g])} tarea(s)",
    key="cmp_grid",
    help="Entran todas sus tareas terminadas.",
)
loose = col_runs.multiselect(
    "Runs sueltos",
    options=list(options),
    format_func=options.get,
    key="cmp_runs",
    placeholder="Elegí uno o más runs",
    help="Se suman a los de la grilla. 📥 = importado de otra base.",
)

selected = []
if grid != NO_GRID:
    grid_runs = sorted(grids[grid], key=lambda r: r["id_r"])
    selected = [(cmp.OWN, r["id_r"]) for r in grid_runs if r["id_r"] in finished]
    left_out = len(grid_runs) - len(selected)
    if left_out:
        col_grid.caption(f"{left_out} tarea(s) de la grilla todavía no terminaron y no entran.")
selected += [key for key in loose if key not in selected]

if not selected:
    st.info("Elegí una grilla o al menos un run para empezar.", icon="👆")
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

# ── CSV ───────────────────────────────────────────────────────────────────────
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
    file_name=f"comparacion_{slug(grid) if grid != NO_GRID else 'runs'}.csv",
    mime="text/csv",
    help="La tabla con todos los hiperparámetros y el corpus de cada run.",
)
