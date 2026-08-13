"""
Página: Administrador del Scheduler del Orquestador.

Permite visualizar, crear, editar y pausar los jobs programados
que el orquestador ejecuta periódicamente.

Los datos se leen/escriben a través de la API REST (`/scheduler/*`).
"""

import os
import sys
from datetime import date, datetime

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

# Opciones fijas para los combobox. Ajustá esta lista a los valores
# reales que use tu orquestador (idle, running, success, error, etc.)
ESTADOS_STATUS = ["idle", "running", "success", "error", "paused"]
OTRO_STATUS = "Otro (personalizado)"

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


def parse_fecha(valor):
    """Convierte lo que venga de la API (string, None, date) a un date válido
    para st.date_input, o None si no se puede interpretar."""
    if not valor:
        return None
    if isinstance(valor, date):
        return valor
    try:
        return datetime.strptime(str(valor)[:10], "%Y-%m-%d").date()
    except (ValueError, TypeError):
        return None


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
# CARGA DE DATOS COMUNES
# ══════════════════════════════════════════════════════════════════════════════
jobs, err = fetch("/scheduler/jobs")

# Intentamos traer el catálogo de redes sociales para armar el combobox de id_sm.
# Si el endpoint todavía no existe, hacemos fallback al number_input original.
social_medias, sm_endpoint_err = fetch("/social-media")
hay_endpoint_sm = sm_endpoint_err is None and social_medias is not None

# ══════════════════════════════════════════════════════════════════════════════
# PESTAÑAS: mejora de navegabilidad principal (separa "ver" de "crear")
# ══════════════════════════════════════════════════════════════════════════════
tab_jobs, tab_nuevo = st.tabs(["📋 Jobs Programados", "➕ Crear Nuevo Job"])

# ══════════════════════════════════════════════════════════════════════════════
# TAB 1 — LISTA DE JOBS
# ══════════════════════════════════════════════════════════════════════════════
with tab_jobs:
    col_titulo, col_refresh = st.columns([5, 1])
    with col_titulo:
        st.subheader("📋 Jobs programados")
    with col_refresh:
        st.markdown("<div style='margin-top:1.8rem'></div>", unsafe_allow_html=True)
        if st.button("🔄 Actualizar", use_container_width=True, key="btn_refresh_top"):
            st.session_state["jobs_refresh"] += 1
            st.rerun()

    if err:
        st.error(err)
    elif not jobs:
        st.info(
            "No hay jobs registrados todavía. "
            "Usá la pestaña 'Crear Nuevo Job' para crear el primero.",
            icon="📭",
        )
    else:
        # ── Filtros: combobox de estado + búsqueda por texto ──────────────────
        col_f1, col_f2 = st.columns([1, 2])
        with col_f1:
            filtro_estado = st.selectbox(
                "Filtrar por estado",
                ["Todos", "● Activos", "⏸ Pausados"],
                key="filtro_estado",
            )
        with col_f2:
            filtro_texto = st.text_input(
                "Buscar por servicio o red social",
                placeholder="ej. mercadolibre",
                key="filtro_texto",
            )

        jobs_filtrados = []
        for job in jobs:
            es_activo = bool(job.get("enabled_s", False))
            if filtro_estado == "● Activos" and not es_activo:
                continue
            if filtro_estado == "⏸ Pausados" and es_activo:
                continue
            if filtro_texto:
                texto = filtro_texto.lower()
                campos = f"{job.get('service_s', '')} {job.get('red_social', '')}".lower()
                if texto not in campos:
                    continue
            jobs_filtrados.append(job)

        st.caption(f"Mostrando {len(jobs_filtrados)} de {len(jobs)} jobs")

        if not jobs_filtrados:
            st.info("Ningún job coincide con el filtro aplicado.", icon="🔎")

        for job in jobs_filtrados:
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

                # ── Edición inline del job (mejora de navegabilidad: no hay
                # que salir de la lista ni ir a otra página para editar) ──────
                with st.expander(f"✏️ Editar job #{job['id_schedule']}"):
                    with st.form(f"form_editar_{job['id_schedule']}"):
                        col_e1, col_e2 = st.columns(2)

                        with col_e1:
                            edit_service_s = st.text_input(
                                "Nombre del servicio",
                                value=job.get("service_s", ""),
                                key=f"edit_service_{job['id_schedule']}",
                            )
                            edit_script_path = st.text_input(
                                "Ruta del script",
                                value=job.get("script_path", ""),
                                key=f"edit_script_{job['id_schedule']}",
                            )

                        with col_e2:
                            status_actual = job.get("status_s") or ESTADOS_STATUS[0]
                            opciones_status = ESTADOS_STATUS + [OTRO_STATUS]
                            idx_status = (
                                opciones_status.index(status_actual)
                                if status_actual in ESTADOS_STATUS
                                else len(ESTADOS_STATUS)
                            )
                            edit_status_sel = st.selectbox(
                                "Estado",
                                opciones_status,
                                index=idx_status,
                                key=f"edit_status_sel_{job['id_schedule']}",
                            )
                            if edit_status_sel == OTRO_STATUS:
                                edit_status_final = st.text_input(
                                    "Estado personalizado",
                                    value=status_actual if status_actual not in ESTADOS_STATUS else "",
                                    key=f"edit_status_custom_{job['id_schedule']}",
                                )
                            else:
                                edit_status_final = edit_status_sel

                            edit_window_start = st.date_input(
                                "Inicio de ventana",
                                value=parse_fecha(job.get("window_start_time")),
                                key=f"edit_window_{job['id_schedule']}",
                            )

                        guardar = st.form_submit_button("💾 Guardar cambios", use_container_width=True)

                        if guardar:
                            payload_edit = {
                                "service_s": edit_service_s or None,
                                "script_path": edit_script_path or None,
                                "status_s": edit_status_final or None,
                                "window_start_time": str(edit_window_start) if edit_window_start else None,
                            }
                            _, edit_err = fetch(
                                f"/scheduler/jobs/{job['id_schedule']}",
                                method="PATCH",
                                payload=payload_edit,
                            )
                            if edit_err:
                                st.error(edit_err)
                            else:
                                st.toast("Job actualizado correctamente.", icon="✅")
                                st.rerun()

# ══════════════════════════════════════════════════════════════════════════════
# TAB 2 — CREAR NUEVO JOB
# ══════════════════════════════════════════════════════════════════════════════
with tab_nuevo:
    st.subheader("➕ Crear nuevo job")

    # IDs de red social que ya tienen un schedule asignado (id_sm es UNIQUE
    # en la tabla, así que no tiene sentido ofrecerlos de nuevo en el combo).
    ids_sm_usados = {j["id_sm"] for j in jobs} if jobs else set()

    with st.form("form_nuevo_job"):
        col_a, col_b = st.columns(2)

        with col_a:
            if hay_endpoint_sm:
                disponibles = [
                    sm for sm in social_medias if sm.get("id_sm") not in ids_sm_usados
                ]
                if disponibles:
                    id_sm = st.selectbox(
                        "Red social (id_sm)",
                        options=[sm["id_sm"] for sm in disponibles],
                        format_func=lambda i: next(
                            f"{sm['id_sm']} — {sm.get('nombre', sm.get('red_social', ''))}"
                            for sm in disponibles
                            if sm["id_sm"] == i
                        ),
                        help="Solo se muestran redes sociales que todavía no tienen un schedule.",
                    )
                else:
                    st.info("Todas las redes sociales ya tienen un schedule asignado.")
                    id_sm = None
            else:
                # Fallback: no existe (todavía) un endpoint /social-media
                st.caption(
                    "ℹ️ No se encontró el endpoint `/social-media`; usando ingreso manual. "
                    "Agregalo en la API para tener este campo como combobox."
                )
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
            status_sel = st.selectbox(
                "Estado inicial (opcional)",
                ["(sin definir)"] + ESTADOS_STATUS + [OTRO_STATUS],
            )
            if status_sel == OTRO_STATUS:
                status_s = st.text_input("Estado personalizado", placeholder="ej. en_espera")
            elif status_sel == "(sin definir)":
                status_s = ""
            else:
                status_s = status_sel

        submitted = st.form_submit_button("💾 Crear job", use_container_width=True)

        if submitted:
            if not service_s or not script_path:
                st.error("El nombre del servicio y la ruta del script son obligatorios.")
            elif id_sm is None:
                st.error("No hay una red social disponible para asignar.")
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
                        "Andá a la pestaña 'Jobs Programados' para verlo."
                    )
                    st.session_state["jobs_refresh"] += 1