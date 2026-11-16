"""
Página: Dashboard. El estado de ReTópico de un vistazo (la entrada de la app
es la portada, `app.py`). Responde, en este orden:

1. ¿Qué está pasando ahora? La tarea que corre (con su barra), la cola y el
   recolección. Se refresca sola.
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

# Asegurar que components/ esté en el path cuando se corre desde pages/
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from components.api import fetch
from components.sidebar import NAV, render_sidebar
from components.tasks import render_progress
from components.ui import con_miles, metric_card, metric_row, numero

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
    return fetch("/collection/foros")


@st.cache_data(ttl=CACHE_SECS, show_spinner=False)
def load_snapshots():
    return fetch("/snapshots")


@st.cache_data(ttl=CACHE_SECS, show_spinner=False)
def load_coverage():
    return fetch("/preprocessing/coverage")


def _run_title(run: dict) -> str:
    return run.get("desc_r") or f"Tarea {run['id_r']}"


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
    metric_row([(*card, helps.get(card[2])) for card in cards], "tarjeta_ahora_", with_value=True)

    collecting_now = [j for j in jobs if j["status_s"] == "RUNNING"]
    if collecting_now:
        redes = ", ".join(j["red_social"] for j in collecting_now)
        st.markdown(f":orange-badge[:material/travel_explore: recolección corriendo] {redes}")
    elif any(j["status_s"] == "ERROR" for j in jobs):
        st.markdown(":red-badge[:material/travel_explore: recolección detenida] "
                    "hay una parada activa (ver los avisos de abajo).")
    else:
        st.caption(":material/travel_explore: Recolección sin nada corriendo en este momento.")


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
    notices.append((f"Recolección detenida: {len(jobs_error)} schedule(s) en ERROR. "
                    "No arranca nada hasta reactivarlos.",
                    "pages/Recoleccion.py", "Ir a Recolección"))

forums_no_id = [f for f in forums if f.get("estado") == "sin_identificador"]
if forums_no_id:
    notices.append((f"{len(forums_no_id)} foro(s) sin identificador: el recolector los saltea.",
                    "pages/Recoleccion.py", "Ir a Recolección"))

without_language = summary.get("messages_without_language") or 0
if without_language:
    notices.append((f"{numero(without_language)} mensaje(s) sin idioma detectado: no entran en "
                    "las tareas que filtran por idioma.",
                    "pages/Mensajes.py", "Ir a Mensajes"))

if snapshots and summary.get("messages"):
    # El más nuevo por id: `date_ss` es de cuándo se creó, y el id también.
    latest = max(snapshots, key=lambda s: s["id_ss"])
    new_messages = summary["messages"] - (latest.get("msg_qtty_ss") or 0)
    if new_messages > 0:
        notices.append((f"{numero(new_messages)} mensaje(s) nuevos desde el snapshot "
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
        coverage = results.get("assignment_coverage", {})
        # Sobre los mensajes con texto: los de tópicos reales más los outliers.
        outliers = coverage.get("messages_outlier")
        measured = (coverage.get("messages") or 0) + (outliers or 0)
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
            "lift_norm": coverage.get("lift_normalized"),
            "outliers": outliers / measured if outliers is not None and measured else None,
            "lift": coverage.get("value"),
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
         "—" if pd.isna(latest["mensajes"]) else f"{numero(int(latest['mensajes']))}", None),
    ]
    cols = st.columns([1, 1, 1, 1], vertical_alignment="center")
    for i, (col, (color, icon, label, value, help_text)) in enumerate(zip(cols, cards)):
        with col:
            metric_card(f"tarjeta_{i + 5}", color, icon, label, value, help=help_text)
    cols[3].page_link("pages/Topicos.py", label="Ver tópicos", icon=":material/arrow_forward:")

    st.markdown("**Comparación entre runs**")
    st.dataframe(
        con_miles(df, ["mensajes", "tópicos"]),
        hide_index=True,
        width="stretch",
        # Primero las métricas, que es lo que se compara; los nombres (largos y
        # casi iguales entre runs de una grilla) al final.
        column_order=["id_r", "modelo", "tipo", "tópicos", "diversidad", "npmi", "c_v",
                      "lift_norm", "outliers", "lift", "mensajes", "fecha", "tarea", "instancia"],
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
            "lift_norm": st.column_config.NumberColumn(
                "lift norm.", format="%.3f",
                help="assignment_coverage: lift normalizado, hasta 1 (techo), con 0 = azar; "
                     "negativo es peor y puede bajar de -1 en un tópico grande. Es el que "
                     "se compara entre runs. Vacío en un resultado anterior a la versión 3: "
                     "recalculalo en Tópicos."),
            "outliers": st.column_config.NumberColumn(
                "outliers", format="percent",
                help="assignment_coverage: proporción de los mensajes con texto que quedaron en "
                     "los outliers. No entran en el lift ni en las demás métricas globales, así "
                     "que un modelo puede mejorarlas mandándoles mensajes. Vacío en un resultado "
                     "anterior a la versión 4."),
            "lift": st.column_config.NumberColumn(
                "lift", format="%.2f",
                help="assignment_coverage: el lift crudo, cobertura de los mensajes por su tópico "
                     "contra el azar (1). Crece con los tópicos chicos: de referencia."),
        },
    )
    st.caption("Las métricas salen de las evaluaciones terminadas; un run sin evaluar muestra vacío.")
    st.page_link("pages/Comparar.py", label="Comparar en detalle", icon=":material/arrow_forward:",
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
        con_miles(df_cov[["name_pp", "processed", "porcentaje"]], ["processed"]),
        hide_index=True,
        width="stretch",
        column_config={
            "name_pp": st.column_config.TextColumn("Pipeline"),
            "processed": st.column_config.NumberColumn("Mensajes procesados"),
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

# Una columna por grupo del sidebar, con sus páginas en el mismo orden.
for col, (section, pages) in zip(st.columns(len(NAV)), NAV):
    col.caption(section)
    for page, label, icon, desc in pages:
        with col.container(border=True, key=f"tarjeta_acceso_{page.rsplit('/', 1)[-1][:-3]}"):
            st.page_link(page, label=label, icon=f":material/{icon}:")
            st.caption(desc)
