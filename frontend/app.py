"""
Dashboard principal de ReTópico.

Punto de entrada de la aplicación multi-página. Responde, en este orden:

1. ¿Qué está pasando ahora? La tarea que corre (con su barra), la cola y el
   scraping. Se refresca sola.
2. ¿Qué requiere atención? Avisos que sólo aparecen cuando hay algo, cada uno
   con el link a la página donde se resuelve.
3. ¿Cómo van los modelos? El último run de modelo, la comparación de métricas
   entre runs y cuánto procesó cada pipeline.

El resumen del corpus vive en Mensajes: acá sólo entra lo que pide una acción.
"""

import os
import sys

import pandas as pd
import streamlit as st

# Asegurar que components/ esté en el path (necesario cuando se corre desde pages/)
sys.path.insert(0, os.path.dirname(__file__))
from components.api import fetch
from components.sidebar import render_sidebar
from components.tasks import render_progress

st.set_page_config(
    page_title="Dashboard · ReTópico",
    page_icon="static/retopico_icono.svg",
    layout="wide",
    initial_sidebar_state="expanded",
)

# Lo que corre ahora se mira de cerca; el resto cuenta millones de filas y con
# cinco minutos de atraso sigue diciendo lo mismo.
REFRESH_NOW = "10s"
CACHE_SECS = 300

render_sidebar()


# ── Datos cacheados ───────────────────────────────────────────────────────────
# Los endpoints caros (cuentan el corpus) o grandes (todos los foros) van con
# caché: el dashboard se reejecuta entero con cada click en la página.

@st.cache_data(ttl=CACHE_SECS, show_spinner=False)
def load_summary():
    return fetch("/resumen")


@st.cache_data(ttl=CACHE_SECS, show_spinner=False)
def load_forums():
    return fetch("/scraping/foros")


@st.cache_data(ttl=CACHE_SECS, show_spinner=False)
def load_snapshots():
    return fetch("/snapshots")


@st.cache_data(ttl=CACHE_SECS, show_spinner=False)
def load_coverage():
    return fetch("/preprocessing/coverage")


def _run_title(run: dict) -> str:
    return run.get("desc_r") or f"Tarea {run['id_r']}"


def _card(key: str, color: str, icon: str, label: str, value, help: str | None = None):
    """Un número en su tarjeta, con el ícono de color de lo que cuenta. La `key`
    empieza con `tarjeta_`: entra y se levanta como todas (components/ui.py)."""
    with st.container(border=True, height="stretch", key=key):
        st.markdown(f":{color}[:material/{icon}:] {label}", help=help)
        st.metric(label, value, label_visibility="collapsed")


# ── Encabezado ────────────────────────────────────────────────────────────────
st.title("Dashboard")

salud, err_salud = fetch("/health")
if err_salud:
    st.error(f"API no disponible: {err_salud}", icon=":material/cloud_off:")
    st.stop()
if salud.get("status") == "ok":
    # El punto late: el panel de "Ahora" se refresca solo (ver components/ui.py).
    with st.container(horizontal=True, vertical_alignment="center", gap="small"):
        st.html('<span class="rt-vivo" title="Se actualiza solo"></span>', width="content")
        st.markdown(":green-badge[:material/check: API y base de datos conectadas]")
else:
    st.warning(f"API degradada · base: {salud.get('database')}. {salud.get('error', '')}",
               icon=":material/warning:")

# ══════════════════════════════════════════════════════════════════════════════
# 1 — AHORA
# ══════════════════════════════════════════════════════════════════════════════
st.subheader(":orange[:material/bolt:] Ahora")


@st.fragment(run_every=REFRESH_NOW)
def panel_now():
    runs, err = fetch("/runs")
    if err:
        st.error(err)
        return
    evaluations = fetch("/evaluations")[0] or []
    jobs = fetch("/scheduler/jobs")[0] or []

    running = [r for r in runs if r["status_r"] == "RUNNING"]
    if running:
        for run in running:
            instancia = run.get("instancia") or "sin modelo"
            with st.container(border=True):
                st.markdown(f":orange-badge[corriendo] **{_run_title(run)}** · {run['tipo']} · {instancia}")
                render_progress(run["id_r"])
    else:
        st.caption("No hay ninguna tarea corriendo.")

    def is_cluster(run):
        return bool((run.get("params_r") or {}).get("cluster"))

    interrupted = [r for r in runs if r["status_r"] == "INTERRUPTED"]
    cards = [
        ("blue", "hourglass_empty", "En espera", sum(r["status_r"] == "READY" for r in runs)),
        ("violet", "dns", "En el cluster", sum(is_cluster(r) for r in interrupted)),
        ("orange", "pause_circle", "Interrumpidas", sum(not is_cluster(r) for r in interrupted)),
        ("red", "error", "Con error", sum(r["status_r"] == "ERROR" for r in runs)),
        ("blue", "fact_check", "Por evaluar",
         sum(ev["status_ev"] in ("READY", "RUNNING") for ev in evaluations)),
    ]
    helps = {"Por evaluar": "Evaluaciones en cola o corriendo, de todos los runs."}
    # El valor va en la key: si el número cambia, la tarjeta es nueva y vuelve a
    # entrar con su animación; si no, el refresco no la toca.
    for i, (col, (color, icon, label, value)) in enumerate(zip(st.columns(5), cards)):
        with col:
            _card(f"tarjeta_ahora_{i}_v{value}", color, icon, label, value, help=helps.get(label))

    scraping_now = [j for j in jobs if j["status_s"] == "RUNNING"]
    if scraping_now:
        redes = ", ".join(j["red_social"] for j in scraping_now)
        st.markdown(f":orange-badge[:material/travel_explore: scraping corriendo] {redes}")
    elif any(j["status_s"] == "ERROR" for j in jobs):
        st.markdown(":red-badge[:material/travel_explore: scraping detenido] "
                    "hay una parada activa (ver los avisos de abajo).")
    else:
        st.caption(":material/travel_explore: Scraping sin nada corriendo en este momento.")


panel_now()

st.space("medium")

# ══════════════════════════════════════════════════════════════════════════════
# 2 — REQUIERE ATENCIÓN
# ══════════════════════════════════════════════════════════════════════════════
st.subheader(":red[:material/flag:] Requiere atención")

runs = fetch("/runs")[0] or []
evaluations = fetch("/evaluations")[0] or []
jobs = fetch("/scheduler/jobs")[0] or []
summary = load_summary()[0] or {}
forums = load_forums()[0] or []
snapshots = load_snapshots()[0] or []

# (mensaje, página donde se resuelve, etiqueta del link)
notices = []

runs_error = [r for r in runs if r["status_r"] == "ERROR"]
if runs_error:
    nombres = ", ".join(_run_title(r) for r in runs_error[:3])
    extra = f" y {len(runs_error) - 3} más" if len(runs_error) > 3 else ""
    notices.append((f"{len(runs_error)} tarea(s) con error: {nombres}{extra}.",
                    "pages/Tareas.py", "Ir a Tareas"))

evals_error = [ev for ev in evaluations if ev["status_ev"] == "ERROR"]
if evals_error:
    notices.append((f"{len(evals_error)} evaluación(es) con error.",
                    "pages/Topicos.py", "Ir a Tópicos"))

jobs_error = [j for j in jobs if j["status_s"] == "ERROR"]
if jobs_error:
    notices.append((f"Scraping detenido: {len(jobs_error)} schedule(s) en ERROR. "
                    "No arranca nada hasta reactivarlos.",
                    "pages/Scraping.py", "Ir a Scraping"))

forums_no_id = [f for f in forums if f.get("estado") == "sin_identificador"]
if forums_no_id:
    notices.append((f"{len(forums_no_id)} foro(s) sin identificador: el scraper los saltea.",
                    "pages/Scraping.py", "Ir a Scraping"))

without_language = summary.get("messages_without_language") or 0
if without_language:
    notices.append((f"{without_language:,} mensaje(s) sin idioma detectado: no entran en "
                    "las tareas que filtran por idioma.",
                    "pages/Mensajes.py", "Ir a Mensajes"))

if snapshots and summary.get("messages"):
    # El más nuevo por id: `date_ss` es de cuándo se creó, y el id también.
    latest = max(snapshots, key=lambda s: s["id_ss"])
    new_messages = summary["messages"] - (latest.get("msg_qtty_ss") or 0)
    if new_messages > 0:
        notices.append((f"{new_messages:,} mensaje(s) nuevos desde el snapshot "
                        f"«{latest['name_ss']}»: si vas a comparar corridas, conviene cortar uno nuevo.",
                        "pages/Snapshots.py", "Ir a Snapshots"))
elif not snapshots:
    notices.append(("No hay ningún snapshot: las tareas no son reproducibles.",
                    "pages/Snapshots.py", "Ir a Snapshots"))

if notices:
    # Cada aviso en su contenedor con key: entran de a uno (components/ui.py).
    for i, (text, page, label) in enumerate(notices):
        with st.container(key=f"aviso_{i}"):
            col_text, col_link = st.columns([5, 1], vertical_alignment="center")
            col_text.warning(text, icon=":material/warning:")
            col_link.page_link(page, label=label, icon=":material/arrow_forward:")
else:
    with st.container(key="nada_pendiente"):
        st.success("Nada pendiente.", icon=":material/check_circle:")

st.space("medium")

# ══════════════════════════════════════════════════════════════════════════════
# 3 — MODELOS
# ══════════════════════════════════════════════════════════════════════════════
st.subheader(":violet[:material/model_training:] Modelos")

# Resultado global de cada método, por run: {id_r: {name_em: global}}.
results_by_run: dict[int, dict] = {}
for ev in evaluations:
    if ev["status_ev"] == "FINISHED" and ev.get("global"):
        results_by_run.setdefault(ev["id_r"], {})[ev["name_em"]] = ev["global"]

model_runs = [r for r in runs if r.get("id_mi") is not None and r["status_r"] == "FINISHED"]
if not model_runs:
    st.caption("Todavía no terminó ningún run de modelo.")
else:
    rows = []
    for run in model_runs:
        results = results_by_run.get(run["id_r"], {})
        diversity = results.get("topic_diversity", {})
        flow = results.get("source_flow", {})
        rows.append({
            "id_r": run["id_r"],
            "tarea": _run_title(run),
            "modelo": run.get("modelo"),
            "instancia": run.get("instancia"),
            "tipo": "entrenamiento" if run.get("is_training_r") else "inferencia",
            "fecha": str(run.get("date_r") or "").replace("T", " ")[:16],
            "tópicos": diversity.get("topics") or run.get("topic_qtty_r"),
            "diversidad": diversity.get("value"),
            "npmi": results.get("coherence_npmi", {}).get("value"),
            "c_v": results.get("coherence_cv", {}).get("value"),
            "lift": results.get("assignment_coverage", {}).get("value"),
            "mensajes": flow.get("messages"),
        })
    df = pd.DataFrame(rows).sort_values("id_r", ascending=False)

    latest = df.iloc[0]
    st.markdown(f":violet-badge[último run] **#{latest['id_r']} · {latest['modelo']}** · "
                f"{latest['tipo']} · {latest['fecha']}")
    st.caption(latest["tarea"])
    # Los colores son los de Tópicos: celeste lo que mira las palabras, verde lo
    # descriptivo (de source_flow), violeta el modelo.
    cards = [
        ("violet", "hub", "Tópicos", "—" if pd.isna(latest["tópicos"]) else int(latest["tópicos"]), None),
        ("blue", "text_fields", "Diversidad",
         "—" if pd.isna(latest["diversidad"]) else f"{latest['diversidad']:.3f}",
         "topic_diversity: palabras únicas sobre el total de las top-N de cada tópico."),
        ("green", "insights", "Mensajes asignados",
         "—" if pd.isna(latest["mensajes"]) else f"{int(latest['mensajes']):,}", None),
    ]
    cols = st.columns([1, 1, 1, 1], vertical_alignment="center")
    for i, (col, (color, icon, label, value, help_text)) in enumerate(zip(cols, cards)):
        with col:
            _card(f"tarjeta_{i + 5}", color, icon, label, value, help=help_text)
    cols[3].page_link("pages/Topicos.py", label="Ver tópicos", icon=":material/arrow_forward:")

    st.markdown("**Comparación entre runs**")
    st.dataframe(
        df,
        hide_index=True,
        width="stretch",
        # Primero las métricas, que es lo que se compara; los nombres (largos y
        # casi iguales entre runs de una grilla) al final.
        column_order=["id_r", "modelo", "tipo", "tópicos", "diversidad", "npmi", "c_v",
                      "lift", "mensajes", "fecha", "tarea", "instancia"],
        column_config={
            "id_r": st.column_config.NumberColumn("#", width="small"),
            "diversidad": st.column_config.ProgressColumn(
                format="%.3f", min_value=0.0, max_value=1.0, color="blue",
                help="topic_diversity: de 1/K a 1, más es mejor."),
            "npmi": st.column_config.NumberColumn(
                "NPMI", format="%.3f",
                help="coherence_npmi: de -1 a 1, 0 = azar. Se lee junto con la diversidad."),
            "c_v": st.column_config.ProgressColumn(
                "C_V", format="%.3f", min_value=0.0, max_value=1.0, color="blue",
                help="coherence_cv: de 0 a 1."),
            "lift": st.column_config.NumberColumn(
                "lift", format="%.2f",
                help="assignment_coverage: cobertura de los mensajes por su tópico contra el azar (1)."),
            "mensajes": st.column_config.NumberColumn(format="%d"),
            "tópicos": st.column_config.NumberColumn(format="%d"),
        },
    )
    st.caption("Las métricas salen de las evaluaciones terminadas; un run sin evaluar muestra vacío.")

st.markdown("**Cobertura de preprocesamiento**")
coverage = load_coverage()[0] or []
total_messages = summary.get("messages") or 0
if not coverage:
    st.caption("Ningún pipeline procesó mensajes todavía.")
else:
    df_cov = pd.DataFrame(coverage)
    df_cov["porcentaje"] = 100 * df_cov["processed"] / total_messages if total_messages else None
    st.dataframe(
        df_cov[["name_pp", "processed", "porcentaje"]],
        hide_index=True,
        width="stretch",
        column_config={
            "name_pp": st.column_config.TextColumn("Pipeline"),
            "processed": st.column_config.NumberColumn("Mensajes procesados", format="%d"),
            "porcentaje": st.column_config.ProgressColumn(
                "Del corpus", format="%.2f %%", min_value=0.0, max_value=100.0, color="orange",
                help="Qué parte del corpus entero ya tiene versión de este pipeline.",
            ),
        },
    )

st.space("medium")

# ══════════════════════════════════════════════════════════════════════════════
# ACCESOS RÁPIDOS
# ══════════════════════════════════════════════════════════════════════════════
st.subheader(":blue[:material/explore:] Accesos rápidos")

# Los mismos íconos que el sidebar (components/sidebar.py).
PAGES = [
    ("pages/Tareas.py", "Tareas", "pending_actions", "Encolar corridas y seguir la cola."),
    ("pages/Topicos.py", "Tópicos", "hub", "Tópicos de un run y sus evaluaciones."),
    ("pages/Modelos.py", "Modelos", "model_training", "Algoritmos e instancias."),
    ("pages/Grilla.py", "Grid search", "grid_on", "Grillas de parámetros para el cluster."),
    ("pages/Prompts.py", "Prompts", "edit_note", "Consignas y estrategias del modelo LLM."),
    ("pages/Pipelines.py", "Pipelines", "account_tree", "Recetas de preprocesamiento y sandbox."),
    ("pages/Mensajes.py", "Mensajes", "forum", "Resumen del corpus, muestreo y estadísticas."),
    ("pages/Scraping.py", "Scraping", "travel_explore", "Qué se scrapea, cuándo y cómo salió."),
    ("pages/Snapshots.py", "Snapshots", "inventory_2", "Cortes reproducibles del corpus."),
]
for fila in range(0, len(PAGES), 3):
    for i, (col, (page, label, icon, desc)) in enumerate(zip(st.columns(3), PAGES[fila:fila + 3])):
        with col.container(border=True, height="stretch", key=f"tarjeta_acceso_{fila + i}"):
            st.page_link(page, label=label, icon=f":material/{icon}:")
            st.caption(desc)
