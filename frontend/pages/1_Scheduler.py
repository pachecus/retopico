"""
Página: Administrador del Scheduler del Orquestador.

Permite visualizar, crear, editar y pausar los jobs programados
que el orquestador ejecuta periódicamente.

Los datos se leen/escriben a través de la API REST (`/scheduler/*`).
"""

import os
import sys
import requests
import streamlit as st

# Asegurar que components/ esté en el path cuando se corre desde pages/
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from components.sidebar import render_sidebar

API_BASE = os.getenv("API_BASE_URL", "http://api:8404")

st.set_page_config(
    page_title="Scheduler — uy-social",
    page_icon="📅",
    layout="wide",
    initial_sidebar_state="expanded",
)

# ── Estilos específicos de esta página ────────────────────────────────────────
st.markdown(
    """
    <style>
    .stApp { background-color: #0f172a; }
    h1, h2, h3 { color: #f1f5f9 !important; }
    p, label, span { color: #cbd5e1; }

    /* Badge de estado */
    .badge-activo  { background:#065f46;color:#6ee7b7;padding:2px 10px;border-radius:20px;font-size:.8rem;font-weight:600; }
    .badge-pausado { background:#78350f;color:#fbbf24;padding:2px 10px;border-radius:20px;font-size:.8rem;font-weight:600; }

    /* Tarjeta de job */
    .job-card {
        background:#1e293b;
        border:1px solid #334155;
        border-radius:12px;
        padding:1.2rem 1.5rem;
        margin-bottom:.8rem;
    }
    .job-card h4 { color:#60a5fa; margin:0 0 .4rem; }
    .job-card p  { color:#94a3b8; font-size:.85rem; margin:0; }

    /* Botón primario override */
    div[data-testid="stButton"] > button {
        background: linear-gradient(135deg,#3b82f6,#2563eb);
        color:white;
        border:none;
        border-radius:8px;
        font-weight:600;
    }
    div[data-testid="stButton"] > button:hover {
        background: linear-gradient(135deg,#2563eb,#1d4ed8);
    }
    </style>
    """,
    unsafe_allow_html=True,
)

# ── Sidebar ───────────────────────────────────────────────────────────────────
render_sidebar()


# ── Helper ────────────────────────────────────────────────────────────────────
def fetch(endpoint: str, method: str = "GET", payload: dict | None = None):
    """Llama a la API y devuelve (data, error_msg)."""
    url = f"{API_BASE}{endpoint}"
    try:
        if method == "GET":
            r = requests.get(url, timeout=10)
        elif method == "POST":
            r = requests.post(url, json=payload, timeout=10)
        elif method == "PATCH":
            r = requests.patch(url, json=payload, timeout=10)
        elif method == "DELETE":
            r = requests.delete(url, timeout=10)
        else:
            return None, "Método HTTP no soportado"
        r.raise_for_status()
        return r.json(), None
    except requests.exceptions.ConnectionError:
        return None, f"No se puede conectar a la API en `{API_BASE}`."
    except requests.exceptions.HTTPError as e:
        try:
            detalle = e.response.json().get("detail", e.response.text)
        except Exception:
            detalle = e.response.text
        return None, f"Error {e.response.status_code}: {detalle}"


# ── Estado de sesión ──────────────────────────────────────────────────────────
if "jobs_refresh" not in st.session_state:
    st.session_state["jobs_refresh"] = 0


# ══════════════════════════════════════════════════════════════════════════════
# ENCABEZADO
# ══════════════════════════════════════════════════════════════════════════════
st.title("📅 Administrador del Scheduler")
st.markdown(
    "Gestioná los **jobs programados** del orquestador: creá, pausá y editá "
    "las tareas que se ejecutan periódicamente."
)
st.divider()

# ══════════════════════════════════════════════════════════════════════════════
# LISTA DE JOBS
# ══════════════════════════════════════════════════════════════════════════════
col_titulo, col_refresh = st.columns([5, 1])
with col_titulo:
    st.subheader("📋 Jobs programados")
with col_refresh:
    st.markdown("<div style='margin-top:1.8rem'></div>", unsafe_allow_html=True)
    if st.button("🔄 Actualizar", use_container_width=True):
        st.session_state["jobs_refresh"] += 1

# Cargar jobs desde la API
jobs, err = fetch("/scheduler/jobs")

if err:
    st.error(err)
elif not jobs:
    st.info(
        "No hay jobs registrados todavía. "
        "Usá el formulario de abajo para crear el primero.",
        icon="📭",
    )
else:
    for job in jobs:
        es_activo   = bool(job.get("enabled_s", False))
        badge_class = "badge-activo" if es_activo else "badge-pausado"
        badge_text  = "● Activo" if es_activo else "⏸ Pausado"

        with st.container():
            c_info, c_actions = st.columns([4, 1])

            with c_info:
                last_run = job.get("last_run_s") or "—"
                win_start = job.get("window_start_time") or "—"
                st.markdown(
                    f"""
                    <div class='job-card'>
                        <h4>#{job['id_schedule']} &nbsp; {job['service_s']} &nbsp;
                            <span class='{badge_class}'>{badge_text}</span>
                        </h4>
                        <p>
                            <strong>Red social:</strong> {job['red_social']} &nbsp;|&nbsp;
                            <strong>Script:</strong> <code>{job['script_path']}</code><br>
                            <strong>Estado:</strong> {job.get('status_s') or '—'} &nbsp;|&nbsp;
                            <strong>Inicio ventana:</strong> {win_start} &nbsp;|&nbsp;
                            <strong>Último run:</strong> {last_run}
                        </p>
                    </div>
                    """,
                    unsafe_allow_html=True,
                )

            with c_actions:
                st.markdown("<div style='margin-top:1.4rem'></div>", unsafe_allow_html=True)
                accion_label = "▶️ Activar" if not es_activo else "⏸ Pausar"
                nuevo_estado = not es_activo

                if st.button(accion_label, key=f"toggle_{job['id_schedule']}", use_container_width=True):
                    _, toggle_err = fetch(
                        f"/scheduler/jobs/{job['id_schedule']}",
                        method="PATCH",
                        payload={"enabled_s": nuevo_estado},
                    )
                    if toggle_err:
                        st.error(toggle_err)
                    else:
                        st.toast(
                            f"Job {'activado' if nuevo_estado else 'pausado'} correctamente.",
                            icon="✅",
                        )
                        st.rerun()

st.divider()

# ══════════════════════════════════════════════════════════════════════════════
# CREAR NUEVO JOB
# ══════════════════════════════════════════════════════════════════════════════
st.subheader("➕ Crear nuevo job")

# Cargar social medias disponibles para el selector
sm_data, sm_err = fetch("/scheduler/jobs")  # usamos la lista para saber cuáles ya tienen schedule
# Obtenemos las social medias de los jobs existentes; para el selector de nuevas
# necesitamos todas las sm — por ahora pedimos la lista y mostramos id_sm manualmente
# (cuando haya un endpoint /social-media lo reemplazamos).

with st.expander("Expandir formulario de creación", expanded=False):
    with st.form("form_nuevo_job"):
        col_a, col_b = st.columns(2)

        with col_a:
            id_sm = st.number_input(
                "ID de red social (id_sm)",
                min_value=1,
                step=1,
                help="El id de la red social en la tabla social_media.",
            )
            service_s = st.text_input(
                "Nombre del servicio",
                placeholder="ej. scraper_mercadolibre",
            )

        with col_b:
            script_path = st.text_input(
                "Ruta del script",
                placeholder="ej. /app/scrapers/ml_scraper.py",
            )
            enabled_s = st.checkbox("Activar inmediatamente", value=True)

        col_c, col_d = st.columns(2)
        with col_c:
            window_start = st.date_input(
                "Fecha de inicio de ventana (opcional)",
                value=None,
            )
        with col_d:
            status_s = st.text_input(
                "Estado inicial (opcional)",
                placeholder="ej. idle",
            )

        submitted = st.form_submit_button("💾 Crear job", use_container_width=True)

        if submitted:
            if not service_s or not script_path:
                st.error("El nombre del servicio y la ruta del script son obligatorios.")
            else:
                payload = {
                    "id_sm": int(id_sm),
                    "service_s": service_s,
                    "script_path": script_path,
                    "enabled_s": enabled_s,
                    "window_start_time": str(window_start) if window_start else None,
                    "status_s": status_s or None,
                }
                resultado, create_err = fetch("/scheduler/jobs", method="POST", payload=payload)
                if create_err:
                    st.error(create_err)
                else:
                    st.success(
                        f"✅ Job creado con id `{resultado.get('id_schedule')}`. "
                        "Refrescá la lista para verlo."
                    )
                    st.session_state["jobs_refresh"] += 1
