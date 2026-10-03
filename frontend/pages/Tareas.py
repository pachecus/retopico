"""
Página: Tareas. La tabla `run` es la cola del orquestador de procesamiento.

Nada es sincrónico: encolar devuelve enseguida y el orquestador levanta la tarea
después. Por eso la vista se refresca sola con `st.fragment`.
"""

import os
import sys

from datetime import date

import streamlit as st

from urllib.parse import urlencode

# Asegurar que components/ esté en el path cuando se corre desde pages/
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from components.api import fetch, fetch_binario, fetch_silencioso, subir_archivo
from components.cluster import render_comandos
from components.language import (
    RANGO_PROB_COMPLETO,
    aviso_filtro_incompatible,
    cargar_idiomas,
    params_de_probabilidad,
)
from components.sidebar import render_sidebar
from components.tasks import prefill_task, render_progress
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


def mostrar_aviso(clave: str) -> None:
    """Muestra el aviso guardado en `st.session_state[clave]`, si hay.

    Los botones de la cola corren adentro de un fragment que se refresca solo
    cada REFRESCO_COLA: un `st.error` suelto dura hasta ese refresco y no se
    llega a leer. Guardado en sesión, queda hasta que se vuelva a apretar el
    botón. El valor es `(tipo, texto)`, con tipo "error" o "success".
    """
    aviso = st.session_state.get(clave)
    if aviso:
        tipo, texto = aviso
        (st.error if tipo == "error" else st.success)(texto)


def importador(id_r: int, sufijo: str, etiqueta: str, tipo: str, endpoint: str, ayuda: str) -> None:
    """Un archivo para subir a `endpoint` y su botón de importar.

    Si el import cierra la tarea, se olvidan los archivos que se prepararon
    para exportarla. Una tarea con modelo tiene dos (el CSV procesado no la
    cierra, el .zip sí): cada uno con su `sufijo` en las claves de sesión.
    """
    archivo = st.file_uploader(etiqueta, type=tipo, key=f"upload_{sufijo}_{id_r}", help=ayuda)
    if st.button("📥 Importar", key=f"importar_{sufijo}_{id_r}",
                 disabled=archivo is None, use_container_width=True):
        with st.spinner("Importando..."):
            resultado, err = subir_archivo(endpoint, "archivo", archivo.name, archivo.getvalue())
        if err:
            st.session_state[f"aviso_import_{sufijo}_{id_r}"] = ("error", err)
        else:
            st.session_state[f"aviso_import_{sufijo}_{id_r}"] = ("success", f"✅ {resultado['mensaje']}")
            if resultado.get("status_r") == "FINISHED":
                for clave in ("csv_run", "yaml_run", "txt_run", "cobertura"):
                    st.session_state.pop(f"{clave}_{id_r}", None)
            st.rerun()
    mostrar_aviso(f"aviso_import_{sufijo}_{id_r}")




def run_actions(run: dict, params: dict) -> None:
    """Botones de una tarjeta de la cola, según el estado del run."""
    id_r = run["id_r"]
    state = run["status_r"]
    cols = st.columns(4)

    if state == "READY":
        if cols[0].button(
            "⏸️ Interrumpir", key=f"interrupt_{id_r}", use_container_width=True,
            help="La saca de la cola (pasa a INTERRUPTED). Vuelve con 'Reintentar'.",
        ):
            _, err = fetch(f"/runs/{id_r}/interrupt", method="POST", payload={})
            if err:
                st.error(err)
            else:
                st.rerun()

    if state in ("ERROR", "INTERRUPTED"):
        if cols[0].button(
            "🔁 Reintentar", key=f"retry_{id_r}", use_container_width=True,
            help=(
                "Vuelve a poner esta tarea en READY para que el orquestador la retome."
                + (" Ojo: es del cluster, así que pasaría a correr en local."
                   if params.get("cluster") else "")
            ),
        ):
            _, err = fetch(f"/runs/{id_r}/reintentar", method="POST", payload={})
            if err:
                st.error(err)
            else:
                st.rerun()

        if cols[1].button(
            "🗑️ Borrar", key=f"delete_{id_r}", use_container_width=True,
            help="Sólo si no tiene tópicos ni evaluaciones. Los mensajes ya preprocesados quedan.",
        ):
            st.session_state[f"confirm_delete_{id_r}"] = True

    if cols[3].button(
        "📋 Duplicar", key=f"duplicate_{id_r}", use_container_width=True,
        help="Abre 'Encolar tarea' con las mismas condiciones.",
    ):
        prefill_task(
            **params,
            id_ss=run.get("id_ss"),
            id_pp=run.get("id_pp"),
            id_mi=run.get("id_mi"),
            desc_r=f"{run.get('desc_r') or f'Tarea {id_r}'} (copia)",
        )
        st.rerun()

    # Confirmación en dos pasos: el borrado no se deshace.
    if st.session_state.get(f"confirm_delete_{id_r}"):
        st.warning(f"¿Borrar la tarea **{run.get('desc_r') or id_r}**? No se puede deshacer.")
        yes_col, no_col, _ = st.columns([1, 1, 2])
        if yes_col.button("Sí, borrar", key=f"delete_yes_{id_r}", type="primary"):
            st.session_state.pop(f"confirm_delete_{id_r}", None)
            _, err = fetch(f"/runs/{id_r}", method="DELETE")
            if err:
                st.error(err)
            else:
                st.rerun()
        if no_col.button("Cancelar", key=f"delete_no_{id_r}"):
            st.session_state.pop(f"confirm_delete_{id_r}", None)
            st.rerun()


def apply_prefill(options: dict) -> None:
    """Pasa la precarga de `prefill_task` a las `key` de los widgets de
    "Encolar". Se llama antes de dibujarlos.

    Un valor que ya no está entre las opciones (un snapshot o un pipeline
    borrado, un idioma que dejó de aparecer) se descarta en vez de fallar:
    el selectbox queda en su default y el resto se precarga igual.
    `options` trae la lista válida de cada selector.
    """
    values = st.session_state.pop("_task_prefill", None)
    if values is None:
        return

    def to_date(field):
        return date.fromisoformat(values[field]) if values.get(field) else None

    state = st.session_state

    def choose(key, value, valid):
        # `None` es una opción real de estos selectbox ("corpus completo",
        # "sin modelo"), pero en el estado Streamlit lo lee como "nada
        # elegido" y muestra el placeholder. Sacando la key vuelve al índice
        # 0, que es justamente `None`.
        if value is None:
            state.pop(key, None)
        elif value in valid:
            state[key] = value

    choose("nueva_tarea_id_ss", values.get("id_ss"), options["id_ss"])
    state["nueva_tarea_fecha_inicio"] = to_date("fecha_inicio")
    state["nueva_tarea_fecha_fin"] = to_date("fecha_fin")
    state["nueva_tarea_idiomas"] = [i for i in values.get("idiomas") or [] if i in options["idiomas"]]
    state["nueva_tarea_prob"] = (
        float(values.get("prob_min", RANGO_PROB_COMPLETO[0])),
        float(values.get("prob_max", RANGO_PROB_COMPLETO[1])),
    )
    choose("nueva_tarea_id_pp", values.get("id_pp"), options["id_pp"])
    choose("sb_id_mi_tareas", values.get("id_mi"), options["id_mi"])
    state["nueva_tarea_desc"] = values.get("desc_r") or ""
    state["nueva_tarea_cluster"] = bool(values.get("cluster"))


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
            languages = ", ".join(params.get("idiomas") or []) or "todos"
            confidence = (
                f" (confianza {params.get('prob_min', 0.0):.2f}–{params.get('prob_max', 1.0):.2f})"
                if "prob_min" in params or "prob_max" in params else ""
            )
            destination = " &nbsp;|&nbsp; 🖥️ <strong>Cluster</strong>" if params.get("cluster") else ""
            en_cluster = bool(params.get("cluster"))
            st.markdown(
                f"""
                <div class='tarjeta'>
                    <h4><span class='id-tarea'>#{run['id_r']}</span>{titulo} &nbsp; {badge_estado(run['status_r'])}</h4>
                    <p>
                        <strong>Tipo:</strong> {run['tipo']} &nbsp;|&nbsp;
                        <strong>Pipeline:</strong> {run.get('pipeline') or '—'} &nbsp;|&nbsp;
                        <strong>Instancia:</strong> {instancia} {f"({modelo})" if modelo else ""} &nbsp;|&nbsp;
                        <strong>Corpus:</strong> {corpus} &nbsp;|&nbsp;
                        <strong>Idiomas:</strong> {languages}{confidence} &nbsp;|&nbsp;
                        <strong>Ejecutada:</strong> {ejecutada}{destination}
                    </p>
                </div>
                """,
                unsafe_allow_html=True,
            )
            if run["status_r"] == "RUNNING":
                render_progress(run["id_r"])
            run_actions(run, params)

            es_modelo = run["tipo"] == "modelo"
            with st.expander(
                "📦 Cluster (exportar / importar)",
                expanded=en_cluster and run["status_r"] == "INTERRUPTED",
            ):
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
                            st.session_state[f"aviso_csv_{id_r}"] = ("error", err)
                            st.session_state.pop(f"csv_run_{id_r}", None)
                        else:
                            st.session_state.pop(f"aviso_csv_{id_r}", None)
                            st.session_state[f"csv_run_{id_r}"] = datos
                    mostrar_aviso(f"aviso_csv_{id_r}")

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

                    if es_modelo:
                        # Para un modelo cuyo preprocesamiento ya se hizo en la base:
                        # los textos limpios, que es lo que lee modeling_standalone.
                        if st.button("🧹 Preparar textos procesados", key=f"prep_txt_{id_r}",
                                     help="id_m y mensaje_procesado, ya limpios con el pipeline de la tarea.",
                                     use_container_width=True):
                            with st.spinner("Exportando textos..."):
                                datos, err = fetch_binario(f"/runs/{id_r}/exportar/textos")
                            if err:
                                st.session_state[f"aviso_txt_{id_r}"] = ("error", err)
                                st.session_state.pop(f"txt_run_{id_r}", None)
                            else:
                                st.session_state.pop(f"aviso_txt_{id_r}", None)
                                st.session_state[f"txt_run_{id_r}"] = datos
                        mostrar_aviso(f"aviso_txt_{id_r}")

                        txt_bytes = st.session_state.get(f"txt_run_{id_r}")
                        if txt_bytes:
                            st.download_button(
                                "⬇️ Descargar textos",
                                data=txt_bytes,
                                file_name=f"run_{id_r}_textos.csv",
                                mime="text/csv",
                                key=f"dl_txt_{id_r}",
                                use_container_width=True,
                            )

                with col_yaml:
                    if st.button("📝 Preparar YAML", key=f"prep_yaml_{id_r}",
                                 help="Config del pipeline + IDs para reimportar el resultado.",
                                 use_container_width=True):
                        with st.spinner("Armando YAML..."):
                            datos, err = fetch_binario(f"/runs/{id_r}/exportar/yaml")
                        if err:
                            st.session_state[f"aviso_yaml_{id_r}"] = ("error", err)
                            st.session_state.pop(f"yaml_run_{id_r}", None)
                        else:
                            st.session_state.pop(f"aviso_yaml_{id_r}", None)
                            st.session_state[f"yaml_run_{id_r}"] = datos
                    mostrar_aviso(f"aviso_yaml_{id_r}")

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

                ayuda_csv = (
                    "La salida de orchestrators/processing_standalone "
                    "(run_<ID>_procesado.csv en el cluster): mismas columnas del CSV "
                    "de entrada + 'mensaje_procesado'."
                )
                with col_import:
                    if es_modelo:
                        importador(
                            id_r, "modelo", "Resultado del modelo (.zip)", "zip",
                            f"/runs/{id_r}/importar/modelo",
                            "La carpeta de salida de orchestrators/modeling_standalone, "
                            "comprimida (run_<ID>_modelo.zip en el cluster). Alcanza con "
                            "manifest.json, topics.json y assignments.csv. Cierra la tarea.",
                        )
                        importador(
                            id_r, "csv", "CSV procesado (si se preprocesó en el cluster)", "csv",
                            f"/runs/{id_r}/importar",
                            ayuda_csv + " Guarda los textos limpios en la base; la tarea "
                            "se cierra con el .zip.",
                        )
                    else:
                        importador(
                            id_r, "csv", "CSV procesado por el cluster", "csv",
                            f"/runs/{id_r}/importar", ayuda_csv + " Cierra la tarea.",
                        )

                if en_cluster:
                    st.divider()
                    render_comandos(run)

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
            etiquetas_run[r["id_r"]] = f"#{r['id_r']} · {titulo} — {r['status_r']}"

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

    # Precarga (Duplicar, o "Crear tarea" desde Mensajes) antes de dibujar.
    apply_prefill({
        "id_ss": [None] + list(etiquetas_snap),
        "id_pp": list(etiquetas_pp),
        "id_mi": [None] + list(etiquetas_mi),
        "idiomas": idiomas_disponibles + [IDIOMA_SIN_DETECTAR],
    })
    # Los defaults van por session_state y no por `value=`/`default=`: con los
    # dos puestos, Streamlit avisa en pantalla cada vez que la precarga pisa uno.
    st.session_state.setdefault("nueva_tarea_fecha_inicio", None)
    st.session_state.setdefault("nueva_tarea_fecha_fin", None)
    st.session_state.setdefault("nueva_tarea_idiomas", [])
    st.session_state.setdefault("nueva_tarea_prob", RANGO_PROB_COMPLETO)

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
        if id_ss is None:
            st.caption(
                "⚠️ Sin snapshot la tarea no es reproducible: si el scraper trae "
                "mensajes nuevos, otra corrida con los mismos filtros no ve el "
                "mismo corpus. Los snapshots se crean en la página Snapshots."
            )
    with col_b:
        fecha_inicio, fecha_fin = st.columns(2)
        f_inicio = fecha_inicio.date_input("Desde", key="nueva_tarea_fecha_inicio")
        f_fin = fecha_fin.date_input("Hasta", key="nueva_tarea_fecha_fin")

    # Idioma y confianza también son scope del run: se guardan en `params_r` y
    # los respetan el conteo, el CSV para el cluster y el orquestador local.
    col_language, col_prob = st.columns(2)
    with col_language:
        selected_languages = st.multiselect(
            "Idioma(s)",
            idiomas_disponibles + [IDIOMA_SIN_DETECTAR],
            format_func=lambda i: "sin detectar" if i == IDIOMA_SIN_DETECTAR else i,
            help=(
                "Vacío = todos. «sin detectar» son los que todavía no pasaron "
                "por la detección de idioma."
            ),
            key="nueva_tarea_idiomas",
        )
    with col_prob:
        prob_range = st.slider(
            "Confianza de la detección",
            min_value=0.0,
            max_value=1.0,
            step=0.05,
            help=(
                "Todo el rango = sin filtrar. Apenas se mueve, quedan afuera "
                "los mensajes sin probabilidad guardada: NULL no entra en "
                "ningún rango."
            ),
            key="nueva_tarea_prob",
        )
    aviso_filtro_incompatible(selected_languages, IDIOMA_SIN_DETECTAR, prob_range)

    # Se arma una sola vez: lo usan el conteo y `params_r`, y con dos copias el
    # número de acá podría dejar de describir al run que se encola.
    language_filters = params_de_probabilidad(prob_range)
    if selected_languages:
        language_filters["idiomas"] = list(selected_languages)

    if f_inicio and f_fin and f_inicio > f_fin:
        st.error("'Desde' no puede ser posterior a 'Hasta'.")
    else:
        query_params = {
            k: v for k, v in {
                "fecha_inicio": f_inicio.isoformat() if f_inicio else None,
                "fecha_fin": f_fin.isoformat() if f_fin else None,
                "id_ss": id_ss,
                **language_filters,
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
            if language_filters:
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
            key="nueva_tarea_id_pp",
        )
        desc_r = st.text_input(
            "Nombre de la tarea",
            placeholder="ej. BERTopic sobre el corpus 2020-2026",
            help="Obligatorio: es lo único que identifica a la tarea en la lista.",
            key="nueva_tarea_desc",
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

    for_cluster = st.checkbox(
        "🖥️ Ejecutar en el cluster",
        key="nueva_tarea_cluster",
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
            params_r.update(language_filters)

            payload = {
                "id_pp": int(id_pp),
                "id_ss": int(id_ss) if id_ss else None,
                "id_mi": int(id_mi) if id_mi else None,
                "desc_r": desc_r.strip(),
                "params_r": params_r or None,
                "is_training_r": is_training_r,
                "for_cluster": for_cluster,
            }
            resultado, err = fetch("/runs", method="POST", payload=payload)
            if err:
                st.error(err)
            else:
                if for_cluster:
                    st.success(
                        f"✅ **{desc_r.strip()}** quedó en INTERRUPTED para el cluster, como "
                        f"tarea #{resultado['id_r']}. En la pestaña 'Cola de tareas', abrí "
                        "'Cluster (exportar / importar)' en su tarjeta y apretá 'Armar comandos'."
                    )
                else:
                    st.success(
                        f"✅ **{desc_r.strip()}** quedó encolada como tarea #{resultado['id_r']}. Mirala en la pestaña "
                        "'Cola de tareas': el orquestador la levanta en su próximo ciclo."
                    )