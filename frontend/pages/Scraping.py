"""
Página: Scraping. Qué se scrapea, a qué hora y cómo salió la última vez.

Una red social puede tener varios jobs: distintos horarios, o distintos
servicios. Los datos van y vienen por la API (`/scheduler/*` y `/scraping/*`).

La pestaña de corpus maneja la ventana anual —qué año se está recolectando, en
todas las redes— y qué foros se recorren.
"""

import os
import sys
from datetime import datetime, time
from html import escape

import streamlit as st

# Asegurar que components/ esté en el path cuando se corre desde pages/
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from components.api import fetch, fetch_silencioso
from components.sidebar import render_sidebar
from components.ui import (
    ESTADOS_REACTIVABLES,
    badge_estado,
    formatear_corrida,
    guardar_toast,
    mostrar_toast_guardado,
    render_log,
)

# El backend rechaza estos dos igual; acá se usan para deshabilitar el botón
# con el motivo a la vista, en vez de ofrecerlo y que falle.
ESTADOS_SIN_BORRADO = {
    "RUNNING": "Está corriendo ahora mismo: borrarlo dejaría la corrida sin dónde cerrar.",
    "ERROR": "Está en ERROR, que es lo que mantiene detenido al orquestador. Reactivalo primero.",
}

st.set_page_config(
    page_title="Scraping — uy-social",
    page_icon="🕸️",
    layout="wide",
    initial_sidebar_state="expanded",
)

# Sin auto-refresco, a diferencia de Tareas: la lista tiene formularios de edición
# adentro y un fragment los pisaría. El botón de arriba refresca a mano.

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
mostrar_toast_guardado()


# ── Helper ────────────────────────────────────────────────────────────────────
@st.dialog("Mover la ventana del corpus")
def confirmar_anio_manual(actual: int, destino: int, piso: int):
    """El "¿estás seguro?" del cambio de año, con el motivo según la dirección.

    No es un aviso genérico: saltear, volver y rehacer tienen consecuencias
    distintas, y la que importa es la de lo que estás por hacer.
    """
    st.markdown(f"### {actual} → {destino}")

    if destino > actual + 1:
        salteados = (f"{actual + 1} queda" if destino == actual + 2
                     else f"{actual + 1} a {destino - 1} quedan")
        st.warning(
            f"**Vas para adelante salteando años.** {salteados} sin "
            "recolectar, y nadie los va a llenar después. El hueco no se nota: "
            "lo único visible es que tienen menos mensajes de los que deberían.",
            icon="⚠️",
        )
    elif destino < actual:
        st.warning(
            f"**Volvés a un año ya cerrado.** No se sobrescribe nada: el "
            "scraper relee y suma sólo lo que falta, así que lo que ya está "
            "queda intacto. Lo que cambia es que los snapshots tomados sobre "
            f"{destino} dejan de representar el año completo, porque lo que "
            "entre ahora queda por encima de su corte.",
            icon="⚠️",
        )
        st.caption(
            "La ventana es una sola para todas las redes: volver hace que "
            "**todos** los scrapers re-recorran ese año. Si lo que te interesa "
            "es un foro puntual, conviene pausar los otros schedules mientras "
            "corre el backfill."
        )
    elif destino == actual:
        st.warning(
            "**Volvés a recorrer el año en curso.** La ventana no se mueve y "
            "ningún mensaje se reescribe: lo que se rehace es la recorrida. "
            "Cada hilo se vuelve a abrir contra la fuente aunque su señal de "
            "cambio diga que no pasó nada, y entra sólo lo que falte — que "
            "normalmente es nada.",
            icon="⚠️",
        )
        st.caption(
            "Sirve cuando no confiás en las marcas: un hilo que cambió sin que "
            "la fuente lo reportara, o mensajes que un scraper viejo no "
            "levantaba y uno corregido sí. Si no hay nada de eso, el resultado "
            "son cero mensajes nuevos y una recorrida de cuota gastada."
        )
    else:
        st.info("Es el avance normal, de a un año.", icon="ℹ️")

    if destino < piso:
        st.info(
            f"El piso del corpus baja de **{piso}** a **{destino}**: pasa a ser "
            "el año en que el corpus empieza.",
            icon="📉",
        )

    st.caption(
        "En todos los casos se invalidan las marcas de completitud, así que la "
        "próxima corrida reabre el catálogo entero. Eso cuesta cuota."
    )

    entendido = st.checkbox("Entiendo lo que implica", key="anio_entendido")
    col_si, col_no = st.columns(2)
    if col_si.button("Mover la ventana", type="primary", use_container_width=True,
                     disabled=not entendido):
        r, err = fetch("/scraping/config/anio", method="PUT",
                       payload={"anio": destino, "forzar": True})
        if err:
            st.error(err)
        else:
            # Se guarda para después del rerun: el diálogo se cierra y el
            # mensaje explica qué acaba de pasar, que es cuando hace falta.
            st.session_state["ventana_aviso"] = r["mensaje"]
            st.rerun()
    if col_no.button("Cancelar", use_container_width=True):
        st.rerun()


@st.dialog("Eliminar job programado")
def confirmar_borrado(job):
    """Confirmación aparte para el borrado, a diferencia de los foros.

    Un foro se vuelve a agregar con un handle; un schedule hay que rearmarlo
    entero, y el botón queda al lado de Pausar, que es inofensivo.
    """
    st.markdown(
        f"Vas a eliminar **{job['red_social']} · {job.get('window_start_time_s')}** "
        f"(`{job['service_s']}`, id `{job['id_schedule']}`)."
    )

    corridas, _ = fetch_silencioso(f"/scheduler/jobs/{job['id_schedule']}/logs")
    if corridas:
        st.info(
            f"Tiene **{len(corridas)}** corrida(s) registrada(s). No se borran: "
            "quedan abajo de la lista, en «Corridas de jobs eliminados».",
            icon="📄",
        )

    col_si, col_no = st.columns(2)
    if col_si.button("Eliminar", type="primary", use_container_width=True):
        _, del_err = fetch(f"/scheduler/jobs/{job['id_schedule']}", method="DELETE")
        if del_err:
            st.error(del_err)
        else:
            st.session_state["jobs_refresh"] += 1
            st.rerun()
    if col_no.button("Cancelar", use_container_width=True):
        st.rerun()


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
    "última vez. Una red puede tener varios jobs, y el orquestador los dispara por reloj."
)
st.divider()

# ══════════════════════════════════════════════════════════════════════════════
# CARGA DE DATOS COMUNES
# ══════════════════════════════════════════════════════════════════════════════
jobs, err = fetch("/scheduler/jobs")

# ══════════════════════════════════════════════════════════════════════════════
# BANNER DE PARADA
# ══════════════════════════════════════════════════════════════════════════════
# El reporte existe desde la primera parada y no se borra: queda como historial.
# Lo que dice si la parada sigue vigente es que haya schedules en ERROR, así que
# el banner mira las dos cosas.
hay_error = any(j.get("status_s") == "ERROR" for j in (jobs or []))
salud, _ = fetch_silencioso("/scheduler/salud")

if hay_error and salud:
    st.error(
        f"**Sistema detenido.** {salud.get('motivo', 'parada')} — "
        f"{', '.join(salud.get('colgados', []))}",
        icon="🛑",
    )
    st.caption(
        "Una corrida quedó colgada, así que se detuvieron todos los jobs. Un scrape "
        "cortado a la mitad puede haber dejado marcas de actualización adelantadas, "
        "y eso no se detecta después."
    )

    with st.expander("🩺 Análisis de la base al momento de la parada", expanded=True):
        st.caption(f"Tomado el {str(salud.get('ts', '')).replace('T', ' ')}")

        conteos = salud.get("conteos", {})
        cols = st.columns(len(conteos) or 1)
        for col, (nombre, valor) in zip(cols, conteos.items()):
            col.metric(nombre.replace("_", " ").capitalize(), f"{valor:,}")

        for nombre, res in salud.get("chequeos", {}).items():
            etiqueta = nombre.replace("_", " ")
            if res.get("estado") == "OK":
                st.success(f"{etiqueta}: {res.get('valor')}", icon="✅")
            else:
                st.error(f"{etiqueta}: {res.get('valor')}", icon="❌")

        por_foro = salud.get("ultimo_mensaje_por_foro", {})
        if por_foro:
            st.markdown("**Último mensaje por foro** — un foro muy atrasado puede ser "
                        "señal de un scrape cortado.")
            st.dataframe(
                [{"Foro": k, "Último mensaje": str(v).replace("T", " ")}
                 for k, v in sorted(por_foro.items(), key=lambda kv: str(kv[1]))],
                use_container_width=True,
                hide_index=True,
                height=260,
            )

    if st.button("🔓 Reactivar todos los schedules", use_container_width=True,
                 key="btn_reactivar_todos"):
        resultado, react_err = fetch("/scheduler/reactivar", method="POST")
        if react_err:
            st.error(react_err)
        else:
            guardar_toast(f"{resultado['reactivados']} schedule(s) en READY. El orquestador "
                          "retoma en menos de un minuto.", icon="✅")
            st.rerun()

    st.divider()

# Intentamos traer el catálogo de redes sociales para armar el combobox de id_sm.
# Si el endpoint todavía no existe, hacemos fallback al number_input original.
social_medias_todas, sm_endpoint_err = fetch("/social-media")
# Para crear un job sólo sirven las activas: un schedule de una red retirada no
# lo levanta el orquestador, así que ofrecerla sería ofrecer algo que no corre.
social_medias = [r for r in (social_medias_todas or []) if r.get("enabled_sm", True)]
hay_endpoint_sm = sm_endpoint_err is None and social_medias_todas is not None

# ══════════════════════════════════════════════════════════════════════════════
# PESTAÑAS: mejora de navegabilidad principal (separa "ver" de "crear")
# ══════════════════════════════════════════════════════════════════════════════
tab_jobs, tab_nuevo, tab_corpus = st.tabs(
    ["📋 Jobs Programados", "➕ Crear Nuevo Job", "🗓️ Corpus y foros"])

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

    # Los avisos de solapamiento van acá arriba y no en cada tarjeta: el problema
    # es de a pares, y en la tarjeta de uno solo no se entiende contra quién.
    solapes, solapes_err = fetch("/scheduler/solapamientos")
    if not solapes_err and solapes:
        st.warning(
            "\n\n".join(
                ["**Ventanas demasiado juntas para un solo worker**"]
                + [f"- {sol['mensaje']}" for sol in solapes]
            ),
            icon="⏱️",
        )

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
                    # La hora va en el título y no en el cuerpo: con varios jobs
                    # por red social, es lo único que los distingue de un vistazo.
                    st.markdown(
                        f"""
                        <div class='job-card'>
                            <h4>{job['red_social']} &nbsp;·&nbsp; {win_start} &nbsp;
                                <span class='{badge_class}'>{badge_text}</span>
                            </h4>
                            <p>
                                <strong>Servicio:</strong> {job['service_s']} &nbsp;|&nbsp;
                                <strong>Estado:</strong> {badge_estado(job.get('status_s'))} &nbsp;|&nbsp;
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
                            guardar_toast(
                                f"Job {'activado' if nuevo_estado else 'pausado'} correctamente.",
                                icon="✅",
                            )
                            st.rerun()

                    # ERROR es terminal: sin este botón, un job que falló queda
                    # muerto salvo que alguien toque la base.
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
                                guardar_toast("Job reactivado: vuelve a estar en READY.", icon="✅")
                                st.rerun()

                    # Deshabilitado y no escondido cuando no se puede: que se vea
                    # el motivo, en vez de preguntarse dónde está el botón.
                    motivo = ESTADOS_SIN_BORRADO.get(job.get("status_s"))
                    if st.button(
                        "🗑 Eliminar",
                        key=f"borrar_{job['id_schedule']}",
                        use_container_width=True,
                        disabled=motivo is not None,
                        help=motivo or "Saca el job. Sus corridas quedan guardadas.",
                    ):
                        confirmar_borrado(job)

                # ── Edición inline del job (mejora de navegabilidad: no hay
                # que salir de la lista ni ir a otra página para editar) ──────
                with st.expander(f"✏️ Editar «{job['red_social']} · {win_start}»"):
                    with st.form(f"form_editar_{job['id_schedule']}"):
                        col_e1, col_e2 = st.columns(2)

                        with col_e1:
                            edit_service_s = st.text_input(
                                "Nombre del servicio",
                                value=job.get("service_s", ""),
                                key=f"edit_service_{job['id_schedule']}",
                            )

                        with col_e2:
                            # El estado no se edita: lo escribe el orquestador. Lo
                            # unico que puede hacer una persona es rearmar el job,
                            # y para eso esta el boton Reactivar.
                            edit_window_start = st.time_input(
                                "Inicio de ventana",
                                value=parse_hora(job.get("window_start_time_s")),
                                key=f"edit_window_{job['id_schedule']}",
                                help="El job tiene que poder cumplir su franja entera antes de medianoche, así que una ventana muy tardía se rechaza al guardar: la franja se mide en horas del mismo día y no da la vuelta.",
                            )

                        guardar = st.form_submit_button("💾 Guardar cambios", use_container_width=True)

                        if guardar:
                            payload_edit = {
                                "service_s": edit_service_s or None,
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
                                guardar_toast("Job actualizado correctamente.", icon="✅")
                                st.rerun()

                # Desde que `last_error_s` salió del esquema, el motivo de un
                # fallo vive únicamente acá.
                with st.expander(f"📄 Logs de «{job['red_social']} · {win_start}»"):
                    corridas, logs_err = fetch(f"/scheduler/jobs/{job['id_schedule']}/logs")
                    if logs_err:
                        st.error(logs_err)
                    elif not corridas:
                        st.caption("Este job todavía no registró ninguna corrida.")
                    else:
                        # El archivo lleva la fecha; se muestra como fecha.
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

    # ── Corridas de jobs que ya no están ──────────────────────────────────────
    # Borrar un schedule no borra su historial: los logs son archivos y la API
    # los monta en sólo lectura. Sin esto quedarían sin camino desde la pantalla.
    huerfanas, huerfanas_err = fetch("/scheduler/logs/huerfanos")
    if not huerfanas_err and huerfanas:
        st.divider()
        st.subheader("🗃️ Corridas de jobs eliminados")
        st.caption(
            "El job ya no existe, pero lo que hizo quedó registrado. "
            "Agrupado por el id que tenía."
        )
        for grupo in huerfanas:
            id_viejo = grupo["id_schedule"]
            with st.expander(
                f"Job eliminado · id {id_viejo} — {len(grupo['corridas'])} corrida(s)"
            ):
                corrida_h = st.selectbox(
                    "Corrida",
                    grupo["corridas"],
                    format_func=formatear_corrida,
                    key=f"corrida_huerfana_{id_viejo}",
                    help="De la más reciente a la más vieja.",
                )
                detalle_h, det_h_err = fetch(
                    f"/scheduler/jobs/{id_viejo}/logs/{corrida_h}"
                )
                if det_h_err:
                    st.error(det_h_err)
                else:
                    render_log(detalle_h["lineas"])

# ══════════════════════════════════════════════════════════════════════════════
# TAB 2 — CREAR NUEVO JOB
# ══════════════════════════════════════════════════════════════════════════════
with tab_nuevo:
    st.subheader("➕ Crear nuevo job")

    with st.form("form_nuevo_job"):
        col_a, col_b = st.columns(2)

        with col_a:
            if hay_endpoint_sm:
                # Se ofrecen todas: una red social puede tener varios schedules,
                # a distintas horas o con distintos servicios.
                # Diccionario y no `next(...)`: sin default larga StopIteration.
                nombres_sm = {
                    sm["id_sm"]: sm.get("name_sm", f"#{sm['id_sm']}")
                    for sm in (social_medias or [])
                }
                id_sm = st.selectbox(
                    "Red social",
                    options=list(nombres_sm),
                    format_func=lambda i: nombres_sm.get(i, f"#{i}"),
                    help="Una red puede tener más de un job: distintos horarios o distintos servicios.",
                )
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
                help="El job tiene que poder cumplir su franja entera antes de medianoche, así que una ventana muy tardía se rechaza al guardar: la franja se mide en horas del mismo día y no da la vuelta.",
            )
        with col_d:
            # Nace armado: no se ofrece elegir otro estado, sería crear algo que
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
                    for aviso in resultado.get("advertencias") or []:
                        st.warning(aviso, icon="⏱️")
                    st.session_state["jobs_refresh"] += 1


# ══════════════════════════════════════════════════════════════════════════════
# TAB 3 — EL CORPUS: PISO Y CONTENEDORES
# ══════════════════════════════════════════════════════════════════════════════
with tab_corpus:
    st.subheader("🗓️ Ventana del corpus")
    st.caption(
        "Qué año se está recolectando, en todas las redes. Cuenta la fecha del "
        "mensaje y no la del video: un comentario de este año sobre un video "
        "viejo entra igual. Cuando el año cierra se congela y se avanza."
    )

    aviso_ventana = st.session_state.pop("ventana_aviso", None)
    if aviso_ventana:
        st.success(aviso_ventana, icon="🗓️")

    aviso_red = st.session_state.pop("red_aviso", None)
    if aviso_red:
        st.success(aviso_red, icon="🛰️")

    cfg, cfg_err = fetch("/scraping/config")
    if cfg_err:
        st.error(cfg_err)
    else:
        cob = cfg["cobertura"]
        c1, c2, c3 = st.columns(3)
        c1.metric("Año", cfg["anio"])
        c2.metric("Foros cubiertos", f"{cob['cubiertos']} / {cob['total']}")
        c3.metric("Pendientes", cob["pendientes"])

        if cob["total"] and cob["pendientes"] == 0:
            st.success(
                f"**{cfg['anio']} está cerrado.** Todos los foros completaron "
                "una pasada limpia sobre este año, y un año pasado no vuelve a "
                "cambiar. Es el momento de congelar un snapshot y avanzar al "
                "siguiente."
            )
        elif cob["pendientes"]:
            st.info(
                f"Faltan **{cob['pendientes']}** foros para cerrar "
                f"{cfg['anio']}. Conviene esperar a que estén en cero antes de "
                "congelar: un snapshot sacado ahora deja tramos a medio recolectar."
            )

        v = cfg["ventana_utc"]
        st.caption(
            f"Ventana `{v['desde']}` a `{v['hasta']}` UTC — del 1 de enero al "
            f"31 de diciembre, en hora uruguaya. El corpus arrancó en "
            f"{cfg['anio_inicio']}. Última vez que se movió: `{cfg['cambiada_en']}`."
        )

        st.divider()
        st.markdown("##### Avanzar al año siguiente")
        st.caption(
            "**Invalida todas las marcas de completitud**, así que la próxima "
            "corrida vuelve a revisar el catálogo entero — es lo que hace que "
            "el año nuevo se recolecte de verdad. Sólo se avanza de a un año: "
            "saltear uno dejaría un hueco en el corpus que después no se nota."
        )

        siguiente = int(cfg["anio"]) + 1
        col_txt, col_btn = st.columns([2, 1])
        with col_txt:
            st.markdown(f"### {cfg['anio']} → {siguiente}")
        with col_btn:
            st.markdown("<div style='margin-top:0.8rem'></div>", unsafe_allow_html=True)
            aplicar = st.button(f"Avanzar a {siguiente}", use_container_width=True,
                                type="primary", key="corpus_btn",
                                disabled=cob["pendientes"] > 0)

        if cob["pendientes"]:
            st.caption(
                "Deshabilitado hasta que no queden foros pendientes: avanzar "
                f"ahora dejaría {cfg['anio']} a medias y sin forma de volver."
            )
        nuevo_anio = siguiente

        if aplicar:
            r, err = fetch("/scraping/config/anio", method="PUT",
                           payload={"anio": int(nuevo_anio)})
            if err:
                st.error(err)
            else:
                st.session_state["ventana_aviso"] = r["mensaje"]
                st.rerun()

        # Aparte del botón de arriba y detrás de un expander: el avance de a un
        # año es la operación normal, esto es la salida de emergencia.
        with st.expander("🔧 Asignar el año a mano"):
            st.caption(
                "Para lo que de a un año no se resuelve: bajar el piso a un año "
                "anterior, o volver a uno ya cerrado porque se agregó un foro "
                "que no existía cuando se recolectó. Pide confirmación y te dice "
                "qué implica antes de hacerlo."
            )
            col_num, col_ir = st.columns([2, 1])
            with col_num:
                destino = st.number_input(
                    "Año del corpus",
                    min_value=2000,
                    max_value=datetime.now().year,
                    value=int(cfg["anio"]),
                    step=1,
                    key="anio_manual",
                    help="Un año futuro no tiene sentido: la ventana no "
                         "abarcaría ningún mensaje existente.",
                )
            with col_ir:
                st.markdown("<div style='margin-top:1.8rem'></div>",
                            unsafe_allow_html=True)
                if st.button("Ver qué implica", use_container_width=True,
                             key="anio_manual_btn"):
                    confirmar_anio_manual(int(cfg["anio"]), int(destino),
                                          int(cfg["anio_inicio"]))

    st.divider()
    st.subheader("🛰️ Redes")
    st.caption(
        "Retirar una red **no borra nada**: sus mensajes siguen siendo corpus y "
        "se consultan igual. Lo que para es la recolección — el orquestador deja "
        "de levantar sus jobs, y sus foros salen de la cuenta de cobertura, que "
        "si no quedarían pendientes para siempre y el año no cerraría nunca."
    )

    redes, redes_err = fetch("/social-media")
    if redes_err:
        st.error(redes_err)
    elif redes:
        for red in redes:
            activa = red.get("enabled_sm", True)
            c_nombre, c_estado, c_btn = st.columns([3, 2, 1])
            c_nombre.markdown(f"**{escape(str(red['name_sm']))}**")
            c_estado.markdown(
                "<small style='color:#16a34a'>● recolectando</small>" if activa
                else "<small style='color:#64748b'>■ retirada</small>",
                unsafe_allow_html=True)
            if c_btn.button("Retirar" if activa else "Reactivar",
                            key=f"red_{red['id_sm']}", use_container_width=True):
                r, err = fetch(f"/social-media/{red['id_sm']}", method="PATCH",
                               payload={"enabled_sm": not activa})
                if err:
                    st.error(err)
                else:
                    st.session_state["red_aviso"] = r["mensaje"]
                    st.rerun()

        st.caption(
            "Reactivar una red **no rehabilita sus jobs**: quedan como los "
            "dejaste. Y sus foros vuelven a contar para la cobertura, así que "
            "los que tengan la marca vieja aparecen pendientes de nuevo."
        )

    st.divider()
    st.subheader("📡 Foros")
    st.caption(
        "Lo que el scraper recorre: un canal de YouTube, un subreddit, un foro. "
        "Se identifican por el handle con el que se le pregunta a la fuente y no "
        "por su nombre, porque el nombre lo cambia quien publica."
    )

    aviso_foro = st.session_state.pop("foro_aviso", None)
    if aviso_foro:
        st.success(aviso_foro, icon="📡")

    if redes:
        with st.expander("➕  Agregar un foro", expanded=False):
            with st.form("form_foro"):
                f1, f2 = st.columns([1, 2])
                with f1:
                    red_sel = st.selectbox(
                        "Red social", options=redes,
                        format_func=lambda r: r["name_sm"], key="foro_red")
                with f2:
                    ext = st.text_input(
                        "Identificador en la fuente", placeholder="tibsonm",
                        help="El handle del canal, el nombre del subreddit o el "
                             "id del foro. El nombre para mostrar lo completa el "
                             "scraper la primera vez que lo resuelve.")
                if st.form_submit_button("Agregar", type="primary"):
                    if not ext.strip():
                        st.error("Falta el identificador.")
                    else:
                        r, err = fetch("/scraping/foros", method="POST",
                                       payload={"id_sm": red_sel["id_sm"],
                                                "external_id_f": ext.strip()})
                        if err:
                            st.error(err)
                        else:
                            # Se guarda para después del rerun: lo que se dibuja
                            # antes de `st.rerun` no se llega a ver.
                            st.session_state["foro_aviso"] = r["mensaje"]
                            st.rerun()

    foros, cont_err = fetch("/scraping/foros")
    if cont_err:
        st.error(cont_err)
    elif not foros:
        st.info("Todavía no hay foros cargados.")
    else:
        sin_id = [f for f in foros if f["estado"] == "sin_identificador"]
        if sin_id:
            st.warning(
                f"**{len(sin_id)} foro(s) sin identificador.** El scraper los "
                "saltea y cierra como si hubiera terminado, así que no se "
                "recolecta nada de ellos. Cargá el handle en cada uno."
            )

        ICONO = {"cubierto": "✅", "pendiente": "⏳", "sin_identificador": "⚠️",
                 "red_retirada": "⏹️"}
        for f in foros:
            col_a, col_b, col_c, col_d = st.columns([3, 3, 3, 1])

            col_a.markdown(
                f"{ICONO[f['estado']]} **{escape(str(f['nombre']))}**  \n"
                f"<small>{escape(str(f['red']))}</small>",
                unsafe_allow_html=True)

            with col_b:
                if f["external_id_f"]:
                    st.markdown(f"`{f['external_id_f']}`")
                else:
                    # Se puede arreglar acá mismo: verlo sin poder corregirlo
                    # obligaba a entrar a la base.
                    nuevo_id = st.text_input(
                        "handle", key=f"id_{f['id_f']}", placeholder="handle",
                        label_visibility="collapsed")
                    if nuevo_id.strip():
                        _, err = fetch(f"/scraping/foros/{f['id_f']}", method="PATCH",
                                       payload={"external_id_f": nuevo_id.strip()})
                        if err:
                            st.error(err)
                        else:
                            st.rerun()

            col_c.markdown(
                f"<small>{f['hilos']:,} publicaciones</small>".replace(",", "."),
                unsafe_allow_html=True)

            with col_d:
                if f["hilos"] == 0:
                    if st.button("Eliminar", key=f"del_{f['id_f']}",
                                 use_container_width=True):
                        _, err = fetch(f"/scraping/foros/{f['id_f']}", method="DELETE")
                        if err:
                            st.error(err)
                        else:
                            st.rerun()
                else:
                    st.markdown(
                        "<small style='color:#64748b'>con datos<br>no se elimina</small>",
                        unsafe_allow_html=True)

        st.caption(
            "✅ cubierto sobre el año en curso  ·  ⏳ le falta una pasada limpia  ·  "
            "⚠️ sin identificador, el scraper lo saltea  ·  ⏹️ su red está "
            "retirada, no se recolecta ni cuenta para la cobertura. "
            "Un foro con publicaciones bajadas no se puede eliminar: se llevaría "
            "mensajes que son parte del corpus."
        )
