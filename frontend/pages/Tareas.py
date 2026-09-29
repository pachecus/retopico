"""
Página: Tareas. La tabla `run` es la cola del orquestador de procesamiento.

Nada es sincrónico: encolar devuelve enseguida y el orquestador levanta la tarea
después. Por eso la vista se refresca sola con `st.fragment`.
"""

import os
import sys

import streamlit as st

from urllib.parse import urlencode

# Asegurar que components/ esté en el path cuando se corre desde pages/
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from components.api import fetch, fetch_binario, fetch_silencioso, subir_archivo
from components.idioma import (
    RANGO_PROB_COMPLETO,
    aviso_filtro_incompatible,
    cargar_idiomas,
    params_de_probabilidad,
)
from components.sidebar import render_sidebar
from components.ui import CSS_COMUN, badge_estado, render_log

st.set_page_config(
    page_title="Tareas — uy-social",
    page_icon="⚙️",
    layout="wide",
    initial_sidebar_state="expanded",
)

# La cola cambia poco; un log en vivo se mira de cerca.
REFRESCO_COLA = "5s"
REFRESCO_LOG = "3s"

# Estados que todavía requieren atención. Lo que no esté acá se considera
# "terminado" (completado, cancelado, etc.) y se puede ocultar de la cola.
ESTADOS_ACTIVOS = {"RUNNING", "READY", "ERROR", "INTERRUPTED"}

st.markdown(CSS_COMUN, unsafe_allow_html=True)
render_sidebar()

st.title("⚙️ Tareas")
st.markdown(
    "Encolá tareas de **preprocesamiento** o de **modelo** y seguí su estado en vivo. "
    "El orquestador levanta la primera que encuentre en `READY`."
)
st.divider()

tab_cola, tab_nueva = st.tabs(["📋 Cola de tareas", "➕ Encolar tarea"])

if st.session_state.pop("_jump_to_encolar", False):
    import streamlit.components.v1 as components
    components.html(
        """
        <script>
            setTimeout(function() {
                const tabs = window.parent.document.querySelectorAll('button[data-baseweb="tab"]');
                if (tabs.length > 1) {
                    tabs[1].click();
                }
            }, 100);
        </script>
        """,
        height=0
    )

# ══════════════════════════════════════════════════════════════════════════════
# TAB 1 — COLA
# ══════════════════════════════════════════════════════════════════════════════
with tab_cola:

    @st.fragment(run_every=REFRESCO_COLA)
    def panel_cola():
        runs, err = fetch("/runs")
        if err:
            st.error(err)
            return
        if not runs:
            st.info(
                "No hay tareas todavía. Usá la pestaña 'Encolar tarea' para crear la primera.",
                icon="📭",
            )
            return

        en_espera = sum(1 for r in runs if r["status_r"] == "READY")
        con_error = sum(1 for r in runs if r["status_r"] == "ERROR")
        terminadas = sum(1 for r in runs if r["status_r"] not in ESTADOS_ACTIVOS)
        # "Otro" = activas que no son ni READY ni ERROR (típicamente RUNNING o INTERRUPTED).
        otro = len(runs) - en_espera - con_error - terminadas

        c1, c2, c3, c4, c5 = st.columns(5)
        c1.metric("En espera", en_espera)
        c2.metric("Con error", con_error)
        c3.metric("Otro", otro)
        c4.metric("Terminadas", terminadas)
        c5.metric("Total", len(runs))

        ocultar_terminadas = st.checkbox(
            "Ocultar tareas terminadas",
            value=True,
            key="cola_ocultar_terminadas",
            help="Muestra sólo las que están en espera, ejecutando, con error o interrumpidas.",
        )
        runs_a_mostrar = (
            [r for r in runs if r["status_r"] in ESTADOS_ACTIVOS] if ocultar_terminadas else runs
        )
        if not runs_a_mostrar:
            st.caption("No hay tareas activas ahora mismo. 🎉")
            return

        for run in runs_a_mostrar:
            corpus = run.get("snapshot") or "corpus completo"
            modelo = run.get("modelo") or ""
            instancia = run.get("instancia") or "sin modelo"
            titulo = run.get("desc_r") or f"Tarea {run['id_r']}"
            ejecutada = str(run.get("date_r") or "").replace("T", " ") or "todavía no"
            params = run.get("params_r") or {}
            idiomas = ", ".join(params.get("idiomas") or []) or "todos"
            confianza = (
                f" (confianza {params.get('prob_min', 0.0):.2f}–{params.get('prob_max', 1.0):.2f})"
                if "prob_min" in params or "prob_max" in params else ""
            )
            destino = " &nbsp;|&nbsp; 🖥️ <strong>Cluster</strong>" if params.get("cluster") else ""
            st.markdown(
                f"""
                <div class='tarjeta'>
                    <h4>{titulo} &nbsp; {badge_estado(run['status_r'])}</h4>
                    <p>
                        <strong>Tipo:</strong> {run['tipo']} &nbsp;|&nbsp;
                        <strong>Pipeline:</strong> {run.get('pipeline') or '—'} &nbsp;|&nbsp;
                        <strong>Instancia:</strong> {instancia} {f"({modelo})" if modelo else ""} &nbsp;|&nbsp;
                        <strong>Corpus:</strong> {corpus} &nbsp;|&nbsp;
                        <strong>Idiomas:</strong> {idiomas}{confianza} &nbsp;|&nbsp;
                        <strong>Ejecutada:</strong> {ejecutada}{destino}
                    </p>
                </div>
                """,
                unsafe_allow_html=True,
            )
            if run["status_r"] in ("ERROR", "INTERRUPTED"):
                if st.button(
                    "🔁 Reintentar",
                    key=f"reintentar_{run['id_r']}",
                    help=(
                        "Vuelve a poner esta tarea en READY para que el orquestador la retome."
                        + (" Ojo: es del cluster, así que pasaría a correr en local."
                           if params.get("cluster") else "")
                    ),
                ):
                    _, err = fetch(f"/runs/{run['id_r']}/reintentar", method="POST", payload={})
                    if err:
                        st.error(err)
                    else:
                        st.rerun()

            with st.expander("📦 Cluster (exportar / importar)"):
                id_r = run["id_r"]
                col_csv, col_yaml, col_import = st.columns(3)

                # Mismo patrón de dos pasos que usa Mensajes.py: un botón
                # dispara la descarga desde la API y guarda los bytes en
                # sesión (con clave por run, para no pisar la de otra fila),
                # recién ahí se puede mostrar el `download_button` real.
                with col_csv:
                    if st.button("📄 Preparar CSV", key=f"prep_csv_{id_r}",
                                 help="Mensajes de esta corrida, listos para el cluster.",
                                 use_container_width=True):
                        with st.spinner("Exportando mensajes..."):
                            datos, err = fetch_binario(f"/runs/{id_r}/exportar/csv")
                        if err:
                            st.error(err)
                            st.session_state.pop(f"csv_run_{id_r}", None)
                        else:
                            st.session_state[f"csv_run_{id_r}"] = datos

                    csv_bytes = st.session_state.get(f"csv_run_{id_r}")
                    if csv_bytes:
                        st.download_button(
                            "⬇️ Descargar CSV",
                            data=csv_bytes,
                            file_name=f"run_{id_r}_mensajes.csv",
                            mime="text/csv",
                            key=f"dl_csv_{id_r}",
                            use_container_width=True,
                        )

                with col_yaml:
                    if st.button("📝 Preparar YAML", key=f"prep_yaml_{id_r}",
                                 help="Config del pipeline + IDs para reimportar el resultado.",
                                 use_container_width=True):
                        with st.spinner("Armando YAML..."):
                            datos, err = fetch_binario(f"/runs/{id_r}/exportar/yaml")
                        if err:
                            st.error(err)
                            st.session_state.pop(f"yaml_run_{id_r}", None)
                        else:
                            st.session_state[f"yaml_run_{id_r}"] = datos

                    yaml_bytes = st.session_state.get(f"yaml_run_{id_r}")
                    if yaml_bytes:
                        st.download_button(
                            "⬇️ Descargar YAML",
                            data=yaml_bytes,
                            file_name=f"run_{id_r}_config.yaml",
                            mime="application/x-yaml",
                            key=f"dl_yaml_{id_r}",
                            use_container_width=True,
                        )

                with col_import:
                    archivo = st.file_uploader(
                        "CSV procesado por el cluster",
                        type="csv",
                        key=f"upload_{id_r}",
                        help=(
                            "La salida de orchestrators/processing_standalone: mismas "
                            "columnas del CSV de entrada + 'mensaje_procesado'."
                        ),
                    )
                    if st.button("📥 Importar", key=f"importar_{id_r}",
                                 disabled=archivo is None, use_container_width=True):
                        with st.spinner("Importando y cerrando la corrida..."):
                            resultado, err = subir_archivo(
                                f"/runs/{id_r}/importar", "archivo", archivo.name, archivo.getvalue()
                            )
                        if err:
                            st.error(err)
                        else:
                            st.success(f"✅ {resultado['mensaje']}")
                            st.session_state.pop(f"csv_run_{id_r}", None)
                            st.session_state.pop(f"yaml_run_{id_r}", None)
                            st.rerun()

    panel_cola()

    st.divider()
    st.subheader("📄 Log de una tarea")

    # El selector va ADENTRO del fragment. Cuando un fragment se reejecuta solo,
    # el script de afuera no corre, así que una variable capturada por closure
    # queda desactualizada. Con `key`, el widget conserva su valor igual.
    @st.fragment(run_every=REFRESCO_LOG)
    def panel_log():
        runs_para_log, err = fetch("/runs")
        if err:
            st.error(err)
            return
        if not runs_para_log:
            st.caption("No hay tareas para inspeccionar.")
            return

        # Mismo filtro que en la cola: si está tildado "Ocultar tareas
        # terminadas", el combo tampoco las ofrece.
        if st.session_state.get("cola_ocultar_terminadas", True):
            runs_para_log = [r for r in runs_para_log if r["status_r"] in ESTADOS_ACTIVOS]
        if not runs_para_log:
            st.caption("No hay tareas activas para inspeccionar.")
            return

        # Diccionario y no `next(...)`: un `next` sin default larga
        # StopIteration cuando el valor guardado ya no está en la lista.
        etiquetas_run = {}
        for r in runs_para_log:
            titulo = r.get("desc_r") or f"Tarea {r['id_r']}"
            etiquetas_run[r["id_r"]] = f"{titulo} — {r['status_r']}"

        elegido = st.selectbox(
            "Tarea",
            options=list(etiquetas_run),
            format_func=lambda i: etiquetas_run.get(i, f"#{i}"),
            key="run_para_log",
        )
        if elegido is None:
            return

        datos, err = fetch_silencioso(f"/runs/{elegido}/log")
        if err:
            st.error(err)
            return
        if datos is None:
            st.caption(
                "La tarea todavía no arrancó: el log aparece cuando el "
                "orquestador la levanta."
            )
            return
        render_log(datos["lineas"])

    panel_log()

# ══════════════════════════════════════════════════════════════════════════════
# TAB 2 — ENCOLAR
# ══════════════════════════════════════════════════════════════════════════════
with tab_nueva:
    st.subheader("➕ Encolar tarea")

    snapshots = fetch("/snapshots")[0] or []
    pipelines = fetch("/preprocessing/pipelines")[0] or []
    instancias = fetch("/model-instances")[0] or []
    idiomas_disponibles, IDIOMA_SIN_DETECTAR = cargar_idiomas()

    etiquetas_pp = {p["id_pp"]: p["name_pp"] for p in pipelines}
    etiquetas_mi = {i["id_mi"]: f"{i['name_mi']} ({i['name_mdl']})" for i in instancias}
    etiquetas_snap = {
        s["id_ss"]: f"{s['name_ss']} ({s['msg_qtty_ss']:,} mensajes)" for s in snapshots
    }

    if not pipelines:
        st.warning(
            "No hay ningún pipeline de preprocesamiento cargado, y una tarea "
            "necesita uno. Hay que crearlo antes de poder encolar.",
            icon="⚠️",
        )

    # Snapshot y rango de fechas van FUERA del form: definen el scope del run
    # y el usuario necesita ver el conteo actualizarse a medida que los toca.
    col_a, col_b = st.columns(2)
    with col_a:
        id_ss = st.selectbox(
            "Corpus",
            options=[None] + list(etiquetas_snap),
            format_func=lambda i: (
                "Corpus completo (sin snapshot)" if i is None else etiquetas_snap.get(i, str(i))
            ),
            help="Un snapshot fija el corte del corpus para que la tarea sea reproducible.",
            key="nueva_tarea_id_ss",
        )
    with col_b:
        fecha_inicio, fecha_fin = st.columns(2)
        f_inicio = fecha_inicio.date_input("Desde", value=None, key="nueva_tarea_fecha_inicio")
        f_fin = fecha_fin.date_input("Hasta", value=None, key="nueva_tarea_fecha_fin")

    # Idioma y confianza también son scope del run: se guardan en `params_r` y
    # los respetan el conteo, el CSV para el cluster y el orquestador local.
    col_idioma, col_prob = st.columns(2)
    with col_idioma:
        idiomas_sel = st.multiselect(
            "Idioma(s)",
            idiomas_disponibles + [IDIOMA_SIN_DETECTAR],
            default=[],
            format_func=lambda i: "sin detectar" if i == IDIOMA_SIN_DETECTAR else i,
            help=(
                "Vacío = todos. «sin detectar» son los que todavía no pasaron "
                "por la detección de idioma."
            ),
            key="nueva_tarea_idiomas",
        )
    with col_prob:
        rango_prob = st.slider(
            "Confianza de la detección",
            min_value=0.0,
            max_value=1.0,
            value=RANGO_PROB_COMPLETO,
            step=0.05,
            help=(
                "Todo el rango = sin filtrar. Apenas se mueve, quedan afuera "
                "los mensajes sin probabilidad guardada: NULL no entra en "
                "ningún rango."
            ),
            key="nueva_tarea_prob",
        )
    aviso_filtro_incompatible(idiomas_sel, IDIOMA_SIN_DETECTAR, rango_prob)

    # Se arma una sola vez: lo usan el conteo y `params_r`, y con dos copias el
    # número de acá podría dejar de describir al run que se encola.
    filtros_idioma = params_de_probabilidad(rango_prob)
    if idiomas_sel:
        filtros_idioma["idiomas"] = list(idiomas_sel)

    if f_inicio and f_fin and f_inicio > f_fin:
        st.error("'Desde' no puede ser posterior a 'Hasta'.")
    else:
        query_params = {
            k: v for k, v in {
                "fecha_inicio": f_inicio.isoformat() if f_inicio else None,
                "fecha_fin": f_fin.isoformat() if f_fin else None,
                "id_ss": id_ss,
                **filtros_idioma,
            }.items()
            if v is not None
        }
        # `doseq`: `idiomas` es una lista y la API la espera repetida
        # (`?idiomas=es&idiomas=pt`).
        conteo, err = fetch(f"/mensajes/conteo?{urlencode(query_params, doseq=True)}")
        if err:
            st.warning(f"No se pudo calcular el conteo: {err}")
        else:
            alcance = "en el snapshot elegido" if id_ss else "en el corpus completo"
            filtros = []
            if f_inicio or f_fin:
                filtros.append("dentro de ese rango de fechas")
            if filtros_idioma:
                filtros.append("con ese filtro de idioma")
            detalle = " y ".join(filtros) if filtros else "(sin filtros)"
            st.caption(f"📊 **{conteo['cantidad']:,}** mensajes {alcance} {detalle}.")

    col_c, col_d = st.columns(2)
    with col_c:
        id_pp = st.selectbox(
            "Pipeline de preprocesamiento",
            options=list(etiquetas_pp),
            format_func=lambda i: etiquetas_pp.get(i, str(i)),
            help="Con qué receta se limpia el texto. Es obligatorio.",
        )
        desc_r = st.text_input(
            "Nombre de la tarea",
            placeholder="ej. BERTopic sobre el corpus 2020-2026",
            help="Obligatorio: es lo único que identifica a la tarea en la lista.",
        )
    with col_d:
        options_mi = [None] + list(etiquetas_mi)
        if "_default_id_mi" in st.session_state:
            default_val = st.session_state.pop("_default_id_mi")
            if default_val in options_mi:
                st.session_state["sb_id_mi_tareas"] = default_val

        id_mi = st.selectbox(
            "Instancia de modelo de tópicos",
            options=options_mi,
            key="sb_id_mi_tareas",
            format_func=lambda i: (
                "Sin modelo (sólo preprocesamiento)" if i is None else etiquetas_mi.get(i, str(i))
            ),
            help="Sin instancia de modelo, la tarea sólo preprocesa.",
        )

        is_training_r = False
        if id_mi is not None:
            inst_obj = next((i for i in instancias if i["id_mi"] == id_mi), None)
            if inst_obj and inst_obj.get("trainable_mdl"):
                has_training = inst_obj.get("has_training_run", False)
                if not has_training:
                    st.info("💡 Esta instancia nunca fue entrenada. Se generará un Run de Entrenamiento.")
                    is_training_r = True
                else:
                    st.info("💡 Esta instancia ya fue entrenada. Se generará un Run de Inferencia.")
                    is_training_r = False

    # Remove the tuple for id_mdl logic
    if id_pp is not None:
        item = next((x for x in pipelines if x["id_pp"] == id_pp), None)
        if item and item.get("desc_pp"):
            st.caption(f"ℹ️ {item['desc_pp']}")

    para_cluster = st.checkbox(
        "🖥️ Ejecutar en el cluster",
        key="nueva_tarea_para_cluster",
        help=(
            "La tarea se encola en INTERRUPTED para que el orquestador local no "
            "la tome. Se exporta desde 'Cluster (exportar / importar)' en la "
            "cola, y al importar el resultado queda en FINISHED."
        ),
    )

    encolar = st.button("▶️ Encolar", use_container_width=True)

    if encolar:
        if not desc_r.strip():
            st.error("El nombre de la tarea es obligatorio.")
        elif f_inicio and f_fin and f_inicio > f_fin:
            st.error("'Desde' no puede ser posterior a 'Hasta'.")
        else:
            params_r = {}
            if f_inicio:
                params_r["fecha_inicio"] = f_inicio.isoformat()
            if f_fin:
                params_r["fecha_fin"] = f_fin.isoformat()
            params_r.update(filtros_idioma)

            payload = {
                "id_pp": int(id_pp),
                "id_ss": int(id_ss) if id_ss else None,
                "id_mi": int(id_mi) if id_mi else None,
                "desc_r": desc_r.strip(),
                "params_r": params_r or None,
                "is_training_r": is_training_r,
                "para_cluster": para_cluster,
            }
            resultado, err = fetch("/runs", method="POST", payload=payload)
            if err:
                st.error(err)
            else:
                if para_cluster:
                    st.success(
                        f"✅ **{desc_r.strip()}** quedó en INTERRUPTED para el cluster. "
                        "Exportá el CSV y el YAML desde la pestaña 'Cola de tareas'."
                    )
                else:
                    st.success(
                        f"✅ **{desc_r.strip()}** quedó encolada. Mirala en la pestaña "
                        "'Cola de tareas': el orquestador la levanta en su próximo ciclo."
                    )