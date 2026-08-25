"""
Página: Scraping.

La recolección de datos: qué se scrapea, a qué hora y cómo salió la última vez.
Cada red social tiene a lo sumo un job (`schedule.id_sm` es UNIQUE), y el
orquestador de scraping los dispara por reloj.

Los datos se leen y escriben a través de la API (`/scheduler/*`).
"""

import os
import sys
from datetime import datetime, time

import streamlit as st

# Asegurar que components/ esté en el path cuando se corre desde pages/
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from components.api import fetch
from components.sidebar import render_sidebar
from components.ui import (
    ESTADOS,
    ESTADOS_REACTIVABLES,
    badge_estado,
    formatear_corrida,
    render_log,
)

st.set_page_config(
    page_title="Scraping — uy-social",
    page_icon="🕸️",
    layout="wide",
    initial_sidebar_state="expanded",
)

# Esta página no se refresca sola, a diferencia de Tareas: la lista de jobs
# tiene formularios de edición y expanders adentro, y un fragment reejecutándose
# solo los pisaría. El refresco es manual, con el botón de arriba.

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
def parse_hora(valor):
    """Convierte lo que venga de la API (string, None, time) a un time válido
    para st.time_input, o None si no se puede interpretar."""
    if not valor:
        return None
    if isinstance(valor, time):
        return valor
    texto = str(valor)[:8]  # "HH:MM:SS" o "HH:MM"
    for formato in ("%H:%M:%S", "%H:%M"):
        try:
            return datetime.strptime(texto, formato).time()
        except (ValueError, TypeError):
            continue
    return None


# ── Estado de sesión ──────────────────────────────────────────────────────────
if "jobs_refresh" not in st.session_state:
    st.session_state["jobs_refresh"] = 0


# ══════════════════════════════════════════════════════════════════════════════
# ENCABEZADO
# ══════════════════════════════════════════════════════════════════════════════
st.title("🕸️ Scraping")
st.markdown(
    "La recolección de datos: **qué se scrapea, a qué hora y cómo salió** la "
    "última vez. Cada red social tiene un job, y el orquestador los dispara por reloj."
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
                    win_start = job.get("window_start_time_s") or "—"
                    st.markdown(
                        f"""
                        <div class='job-card'>
                            <h4>{job['service_s']} &nbsp;
                                <span class='{badge_class}'>{badge_text}</span>
                            </h4>
                            <p>
                                <strong>Red social:</strong> {job['red_social']} &nbsp;|&nbsp;
                                <strong>Estado:</strong> {badge_estado(job.get('status_s'))} &nbsp;|&nbsp;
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

                    # ERROR es terminal: el orquestador no lo rearma nunca. Sin
                    # este botón, un job que falló queda muerto y la única forma
                    # de revivirlo sería tocar la base a mano.
                    if job.get("status_s") in ESTADOS_REACTIVABLES:
                        if st.button(
                            "🔄 Reactivar",
                            key=f"reactivar_{job['id_schedule']}",
                            use_container_width=True,
                            help="Vuelve a poner el job en READY para que el orquestador lo levante.",
                        ):
                            _, react_err = fetch(
                                f"/scheduler/jobs/{job['id_schedule']}",
                                method="PATCH",
                                payload={"status_s": "READY"},
                            )
                            if react_err:
                                st.error(react_err)
                            else:
                                st.toast("Job reactivado: vuelve a estar en READY.", icon="✅")
                                st.rerun()

                # ── Edición inline del job (mejora de navegabilidad: no hay
                # que salir de la lista ni ir a otra página para editar) ──────
                with st.expander(f"✏️ Editar «{job['service_s']}»"):
                    with st.form(f"form_editar_{job['id_schedule']}"):
                        col_e1, col_e2 = st.columns(2)

                        with col_e1:
                            edit_service_s = st.text_input(
                                "Nombre del servicio",
                                value=job.get("service_s", ""),
                                key=f"edit_service_{job['id_schedule']}",
                            )

                        with col_e2:
                            # El estado es un ENUM cerrado en la base: cualquier
                            # valor fuera de estos cinco hace fallar el UPDATE.
                            status_actual = job.get("status_s") or ESTADOS[0]
                            edit_status_final = st.selectbox(
                                "Estado",
                                ESTADOS,
                                index=ESTADOS.index(status_actual) if status_actual in ESTADOS else 0,
                                key=f"edit_status_sel_{job['id_schedule']}",
                                help="RUNNING lo maneja el orquestador; ponerlo a mano deja el job trabado.",
                            )

                            edit_window_start = st.time_input(
                                "Inicio de ventana",
                                value=parse_hora(job.get("window_start_time_s")),
                                key=f"edit_window_{job['id_schedule']}",
                            )

                        guardar = st.form_submit_button("💾 Guardar cambios", use_container_width=True)

                        if guardar:
                            payload_edit = {
                                "service_s": edit_service_s or None,
                                "status_s": edit_status_final or None,
                                "window_start_time_s": edit_window_start.strftime("%H:%M:%S") if edit_window_start else None,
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

                # ── Logs de las corridas de este job ──────────────────────────
                # Desde que `last_error_s` salió del esquema, el motivo de un
                # fallo vive únicamente acá.
                with st.expander(f"📄 Logs de «{job['service_s']}»"):
                    corridas, logs_err = fetch(f"/scheduler/jobs/{job['id_schedule']}/logs")
                    if logs_err:
                        st.error(logs_err)
                    elif not corridas:
                        st.caption("Este job todavía no registró ninguna corrida.")
                    else:
                        # El nombre del archivo lleva la fecha; se muestra como
                        # fecha y no como `schedule_1_20260824_030000`.
                        corrida = st.selectbox(
                            "Corrida",
                            corridas,
                            format_func=formatear_corrida,
                            key=f"corrida_{job['id_schedule']}",
                            help="De la más reciente a la más vieja.",
                        )
                        detalle, det_err = fetch(
                            f"/scheduler/jobs/{job['id_schedule']}/logs/{corrida}"
                        )
                        if det_err:
                            st.error(det_err)
                        else:
                            render_log(detalle["lineas"])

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
                    # Diccionario y no un `next(...)`: el selectbox recuerda su
                    # valor entre reruns, y si esa red ya no está disponible
                    # (alguien le creó un schedule mientras tanto) un `next` sin
                    # default larga StopIteration y se cae la página.
                    nombres_sm = {
                        sm["id_sm"]: sm.get("name_sm", f"#{sm['id_sm']}")
                        for sm in disponibles
                    }
                    id_sm = st.selectbox(
                        "Red social",
                        options=list(nombres_sm),
                        format_func=lambda i: nombres_sm.get(i, f"#{i}"),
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
            enabled_s = st.checkbox("Activar inmediatamente", value=True)

        col_c, col_d = st.columns(2)
        with col_c:
            window_start = st.time_input(
                "Hora de inicio de ventana (Default: 00:00:00)",
                value=time(0, 0, 0),
            )
        with col_d:
            # Un job nuevo nace armado y esperando su hora. No se ofrece elegir
            # otro estado: encolarlo en FINISHED o en ERROR sería crear algo que
            # el orquestador no va a levantar.
            st.markdown("<div style='margin-top:.4rem'></div>", unsafe_allow_html=True)
            st.info("El job se crea en **READY**: queda armado esperando su hora.", icon="ℹ️")

        submitted = st.form_submit_button("💾 Crear job", use_container_width=True)

        if submitted:
            if not service_s:
                st.error("El nombre del servicio es obligatorio.")
            elif id_sm is None:
                st.error("No hay una red social disponible para asignar.")
            else:
                payload = {
                    "id_sm": int(id_sm),
                    "service_s": service_s,
                    "enabled_s": enabled_s,
                    "window_start_time_s": window_start.strftime("%H:%M:%S") if window_start else "00:00:00",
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