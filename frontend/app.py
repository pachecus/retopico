"""
Dashboard principal — uy-social-topic-modeling.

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
    page_title="uy-social-topic-modeling",
    page_icon="📊",
    layout="wide",
    initial_sidebar_state="expanded",
)

# Lo que corre ahora se mira de cerca; el resto cuenta millones de filas y con
# cinco minutos de atraso sigue diciendo lo mismo.
REFRESH_NOW = "10s"
CACHE_SECS = 300

# ── Estilos globales (específicos de esta página) ────────────────────────────
st.markdown(
    """
    <style>
    /* Tarjetas métricas */
    [data-testid="stMetric"] {
        background: #1e293b;
        border-radius: 12px;
        padding: 1rem 1.5rem;
        border: 1px solid #334155;
    }
    [data-testid="stMetricLabel"] { color: #94a3b8 !important; font-size: 0.85rem; }
    [data-testid="stMetricValue"] { color: #f1f5f9 !important; font-size: 2rem; font-weight: 700; }

    /* Títulos */
    h1 { color: #f1f5f9 !important; }
    h2, h3 { color: #cbd5e1 !important; }

    /* Fondo general */
    .stApp { background-color: #0f172a; }
    </style>
    """,
    unsafe_allow_html=True,
)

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


# ── Encabezado ────────────────────────────────────────────────────────────────
st.title("📊 uy-social-topic-modeling")

salud, err_salud = fetch("/health")
if err_salud:
    st.error(f"❌ API no disponible: {err_salud}")
    st.stop()
if salud.get("status") == "ok":
    st.caption("✅ API y base de datos conectadas")
else:
    st.warning(f"⚠️ API degradada — base: {salud.get('database')}. {salud.get('error', '')}")

st.divider()

# ══════════════════════════════════════════════════════════════════════════════
# 1 — AHORA
# ══════════════════════════════════════════════════════════════════════════════
st.subheader("⏱️ Ahora")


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
            st.markdown(f"**{_run_title(run)}** · {run['tipo']} · {instancia}")
            render_progress(run["id_r"])
    else:
        st.caption("No hay ninguna tarea corriendo.")

    def is_cluster(run):
        return bool((run.get("params_r") or {}).get("cluster"))

    interrupted = [r for r in runs if r["status_r"] == "INTERRUPTED"]
    c1, c2, c3, c4, c5 = st.columns(5)
    c1.metric("⏳ En espera", sum(r["status_r"] == "READY" for r in runs))
    c2.metric("🖥️ En el cluster", sum(is_cluster(r) for r in interrupted))
    c3.metric("⏸️ Interrumpidas", sum(not is_cluster(r) for r in interrupted))
    c4.metric("❌ Con error", sum(r["status_r"] == "ERROR" for r in runs))
    c5.metric(
        "📏 Evaluaciones pendientes",
        sum(ev["status_ev"] in ("READY", "RUNNING") for ev in evaluations),
    )

    scraping_now = [j for j in jobs if j["status_s"] == "RUNNING"]
    if scraping_now:
        redes = ", ".join(j["red_social"] for j in scraping_now)
        st.caption(f"🕸️ Scraping corriendo: {redes}")
    elif any(j["status_s"] == "ERROR" for j in jobs):
        st.caption("🕸️ Scraping detenido: hay una parada activa (ver avisos abajo).")
    else:
        st.caption("🕸️ Scraping sin nada corriendo en este momento.")


panel_now()

st.divider()

# ══════════════════════════════════════════════════════════════════════════════
# 2 — REQUIERE ATENCIÓN
# ══════════════════════════════════════════════════════════════════════════════
st.subheader("🔔 Requiere atención")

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
    for text, page, label in notices:
        col_text, col_link = st.columns([5, 1], vertical_alignment="center")
        col_text.warning(text, icon="⚠️")
        col_link.page_link(page, label=label)
else:
    st.success("Nada pendiente. 🎉")

st.divider()

# ══════════════════════════════════════════════════════════════════════════════
# 3 — MODELOS
# ══════════════════════════════════════════════════════════════════════════════
st.subheader("🧠 Modelos")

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
    st.markdown(f"**Último run de modelo:** {latest['tarea']} · {latest['instancia']} "
                f"({latest['modelo']}) · {latest['tipo']} · {latest['fecha']}")
    c1, c2, c3, c4 = st.columns([1, 1, 1, 1], vertical_alignment="center")
    c1.metric("🧩 Tópicos", "—" if pd.isna(latest["tópicos"]) else int(latest["tópicos"]))
    c2.metric("🌈 Diversidad", "—" if pd.isna(latest["diversidad"]) else f"{latest['diversidad']:.3f}",
              help="topic_diversity: palabras únicas sobre el total de las top-N de cada tópico.")
    c3.metric("💬 Mensajes asignados", "—" if pd.isna(latest["mensajes"]) else f"{int(latest['mensajes']):,}")
    c4.page_link("pages/Topicos.py", label="Ver tópicos →")

    st.markdown("**Comparación entre runs**")
    st.dataframe(
        df,
        hide_index=True,
        use_container_width=True,
        column_config={
            "id_r": st.column_config.NumberColumn("#", width="small"),
            "diversidad": st.column_config.NumberColumn(format="%.3f"),
            "npmi": st.column_config.NumberColumn(
                "NPMI", format="%.3f",
                help="coherence_npmi: de -1 a 1, 0 = azar. Se lee junto con la diversidad."),
            "c_v": st.column_config.NumberColumn(
                "C_V", format="%.3f", help="coherence_cv: de 0 a 1."),
            "lift": st.column_config.NumberColumn(
                "lift", format="%.2f",
                help="assignment_coverage: cobertura de los mensajes por su tópico contra el azar (1)."),
            "mensajes": st.column_config.NumberColumn(format="%d"),
            "tópicos": st.column_config.NumberColumn(format="%d"),
        },
    )
    st.caption("Las métricas salen de las evaluaciones terminadas; un run sin evaluar muestra vacío.")
    st.page_link("pages/Comparar.py", label="Comparar en detalle →",
                 help="Elegir qué runs y qué métricas, con gráficos y avisos de comparabilidad.")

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
        use_container_width=True,
        column_config={
            "name_pp": st.column_config.TextColumn("Pipeline"),
            "processed": st.column_config.NumberColumn("Mensajes procesados", format="%d"),
            "porcentaje": st.column_config.ProgressColumn(
                "Del corpus", format="%.2f %%", min_value=0.0, max_value=100.0,
                help="Qué parte del corpus entero ya tiene versión de este pipeline.",
            ),
        },
    )

st.divider()

# ══════════════════════════════════════════════════════════════════════════════
# ACCESOS RÁPIDOS
# ══════════════════════════════════════════════════════════════════════════════
st.subheader("🚀 Accesos rápidos")

PAGES = [
    ("pages/Tareas.py", "⚙️ Tareas", "Encolar corridas y seguir la cola."),
    ("pages/Topicos.py", "🖧 Tópicos", "Tópicos de un run y sus evaluaciones."),
    ("pages/Comparar.py", "📈 Comparar runs", "Métricas de varios runs, lado a lado."),
    ("pages/Modelos.py", "🧠 Modelos", "Algoritmos e instancias."),
    ("pages/Pipelines.py", "🔀 Pipelines", "Recetas de preprocesamiento y sandbox."),
    ("pages/Mensajes.py", "💬 Mensajes", "Resumen del corpus, muestreo y estadísticas."),
    ("pages/Scraping.py", "🌐 Scraping", "Qué se scrapea, cuándo y cómo salió."),
    ("pages/Snapshots.py", "💾 Snapshots", "Cortes reproducibles del corpus."),
]
for fila in range(0, len(PAGES), 4):
    for col, (page, label, desc) in zip(st.columns(4), PAGES[fila:fila + 4]):
        with col.container(border=True):
            st.page_link(page, label=label)
            st.caption(desc)
