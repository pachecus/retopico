"""
Página: Tareas. La tabla `run` es la cola del orquestador de procesamiento.

Nada es sincrónico: encolar devuelve enseguida y el orquestador levanta la tarea
después. Por eso la vista se refresca sola con `st.fragment`.
"""

import os
import sys
import time

from datetime import date

import streamlit as st

from urllib.parse import urlencode

# Asegurar que components/ esté en el path cuando se corre desde pages/
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from components.api import fetch, fetch_silencioso
from components.cluster import (
    ESTADO_EN_CLUSTER,
    espera_en_cluster,
    mostrar_aviso,
    necesita_traer_modelo,
    puede_faltar_preprocesamiento,
    render_cluster,
    render_rescate_preprocesamiento,
    render_traer_modelo,
)
from components.language import (
    RANGO_PROB_COMPLETO,
    aviso_filtro_incompatible,
    cargar_idiomas,
    params_de_probabilidad,
)
from components.sidebar import render_sidebar
from components.sources import (
    cargar_redes,
    fuentes_de_params,
    selector_fuentes,
    texto_fuentes,
)
from components.tasks import prefill_task, render_progress
from components.ui import CSS_COMUN, badge_md, metric_card, render_log

st.set_page_config(
    page_title="Tareas · ReTópico",
    page_icon="static/retopico_icono.svg",
    layout="wide",
    initial_sidebar_state="expanded",
)

# La cola cambia poco; un log en vivo se mira de cerca.
REFRESCO_COLA = "5s"
REFRESCO_LOG = "3s"

# Tarjetas que se dibujan de una vez en la cola (y cuántas suma "Ver más").
PAGE_SIZE = 20

# Cuánto queda marcada una tarea que acaba de terminar o fallar: su anillo y
# que siga a la vista aunque se oculten las terminadas.
JUST_CHANGED_SECS = 8

# Estados que todavía requieren atención. Lo que no esté acá se considera
# "terminado" (completado, cancelado, etc.) y se puede ocultar de la cola.
ESTADOS_ACTIVOS = {"RUNNING", "READY", "ERROR", "INTERRUPTED"}


def _duplicate(run: dict, params: dict) -> None:
    """"Duplicar": precarga el formulario y salta a "Encolar". Va en el callback
    del botón: escribir la pestaña durante la corrida no la mueve si el usuario
    la había tocado. El botón está en el fragment de la cola, que no redibuja las
    pestañas: de ahí el rerun de la página entera."""
    id_r = run["id_r"]
    prefill_task(
        **params,
        id_ss=run.get("id_ss"),
        id_pp=run.get("id_pp"),
        id_mi=run.get("id_mi"),
        desc_r=f"{run.get('desc_r') or f'Tarea {id_r}'} (copia)",
    )
    st.session_state["tareas_tab"] = TAB_NUEVA
    st.rerun(scope="app")


def run_actions(run: dict, params: dict) -> None:
    """Botones de una tarjeta de la cola, según el estado del run. Se acomodan de
    izquierda a derecha, sin huecos."""
    id_r = run["id_r"]
    state = run["status_r"]
    cols = iter(st.columns(4))

    if state == "READY":
        if next(cols).button(
            "Interrumpir", icon=":material/pause:", key=f"interrupt_{id_r}", width="stretch",
            help="La saca de la cola (pasa a INTERRUPTED). Vuelve con 'Reintentar'.",
        ):
            _, err = fetch(f"/runs/{id_r}/interrupt", method="POST", payload={})
            if err:
                st.error(err)
            else:
                st.rerun()

    # En una del cluster, INTERRUPTED es "esperando el resultado": reintentarla la
    # mandaría a correr en local.
    if state in ("ERROR", "INTERRUPTED") and not params.get("cluster"):
        if next(cols).button(
            "Reintentar", icon=":material/replay:", key=f"retry_{id_r}", width="stretch",
            help="Vuelve a poner la tarea en la cola para que el orquestador la retome.",
        ):
            _, err = fetch(f"/runs/{id_r}/reintentar", method="POST", payload={})
            if err:
                st.error(err)
            else:
                st.rerun()

    if state in ("ERROR", "INTERRUPTED"):
        if next(cols).button(
            "Borrar", icon=":material/delete:", key=f"delete_{id_r}", width="stretch",
            help="Sólo si no tiene tópicos ni evaluaciones. Los mensajes ya preprocesados quedan.",
        ):
            st.session_state[f"confirm_delete_{id_r}"] = True

    next(cols).button(
        "Duplicar", icon=":material/content_copy:", key=f"duplicate_{id_r}", width="stretch",
        help="Abre 'Encolar tarea' con las mismas condiciones.",
        on_click=_duplicate, args=(run, params),
    )

    # Confirmación en dos pasos: el borrado no se deshace.
    if st.session_state.get(f"confirm_delete_{id_r}"):
        st.warning(f"¿Borrar la tarea **{run.get('desc_r') or id_r}**? No se puede deshacer.",
                   icon=":material/warning:")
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


def run_card(run: dict, redes: list[dict], recent: bool = False) -> None:
    """La tarjeta de una tarea en la cola. `recent`: acaba de cambiar de estado,
    y su badge lo marca con un salto y un anillo (ver MOVIMIENTO_CSS)."""
    corpus = run.get("snapshot") or "corpus completo"
    modelo = run.get("modelo") or ""
    instancia = run.get("instancia") or "sin modelo"
    titulo = run.get("desc_r") or f"Tarea {run['id_r']}"
    esperando = espera_en_cluster(run)
    ejecutada = str(run.get("date_r") or "").replace("T", " ") or (
        "esperando el resultado del cluster" if esperando else "todavía no"
    )
    params = run.get("params_r") or {}
    languages = ", ".join(params.get("idiomas") or []) or "todos"
    confidence = (
        f" (confianza {params.get('prob_min', 0.0):.2f}–{params.get('prob_max', 1.0):.2f})"
        if "prob_min" in params or "prob_max" in params else ""
    )
    sources = texto_fuentes(fuentes_de_params(params, redes))
    state = ESTADO_EN_CLUSTER if esperando else run["status_r"]
    with st.container(border=True, key=f"run_{run['id_r']}"):
        c_title, c_state = st.columns([6, 1], vertical_alignment="center")
        # El id es el que usan los archivos y comandos del cluster.
        c_title.markdown(f":gray[#{run['id_r']}] **{titulo}**")
        # La key lleva el estado: la que corre late (ver MOVIMIENTO_CSS).
        state_key = f"estado_run_{run['id_r']}_{state.replace(' ', '_')}" + ("_recien" if recent else "")
        c_state.container(key=state_key, width="content").markdown(badge_md(state))
        detail = [
            f":gray[tipo] {run['tipo']}",
            f":gray[pipeline] {run.get('pipeline') or '—'}",
            f":gray[instancia] {instancia}" + (f" ({modelo})" if modelo else ""),
            f":gray[corpus] {corpus}",
            f":gray[idiomas] {languages}{confidence}",
            f":gray[ejecutada] {ejecutada}",
        ]
        if params.get("cluster"):
            detail.append(":violet-badge[:material/dns: cluster]")
        st.markdown(" · ".join(detail))
        st.caption(f"Fuentes: {sources}")
        if run["status_r"] == "RUNNING":
            render_progress(run["id_r"])
        run_actions(run, params)

        if esperando:
            with st.expander("Correr en el cluster", expanded=True, icon=":material/dns:"):
                render_cluster(run)
        elif necesita_traer_modelo(run):
            with st.expander("Traer el modelo entrenado a tu PC", icon=":material/download:"):
                render_traer_modelo(run)
        if puede_faltar_preprocesamiento(run):
            with st.expander("Importar el preprocesamiento", icon=":material/upload:"):
                render_rescate_preprocesamiento(run)


def _paged_cards(runs: list[dict], limit_key: str, redes: list[dict], recent: set) -> None:
    """Las primeras tarjetas y un "Ver más" que suma otras tantas. Es sólo lo que
    se dibuja: la lista entera ya vino de la API."""
    limit = st.session_state.get(limit_key, PAGE_SIZE)
    for run in runs[:limit]:
        run_card(run, redes, recent=run["id_r"] in recent)
    if len(runs) > limit:
        st.button(f"Ver más (quedan {len(runs) - limit})", icon=":material/expand_more:",
                  key=f"{limit_key}_mas", width="stretch",
                  on_click=lambda: st.session_state.update({limit_key: limit + PAGE_SIZE}))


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
    # El selector guarda los excluidos (ver `selector_fuentes`). Sin `foros`
    # entran todos, así que no queda ninguno excluido.
    foros = values.get("foros")
    state["nueva_tarea_foros_excluidos"] = (
        set() if foros is None else set(options["foros"]) - set(foros)
    )
    choose("nueva_tarea_id_pp", values.get("id_pp"), options["id_pp"])
    choose("sb_id_mi_tareas", values.get("id_mi"), options["id_mi"])
    state["nueva_tarea_desc"] = values.get("desc_r") or ""
    state["nueva_tarea_cluster"] = bool(values.get("cluster"))


# Las clases del log (components/ui.py).
st.markdown(CSS_COMUN, unsafe_allow_html=True)
render_sidebar()

st.title("Tareas")
st.caption(
    "Encolá tareas de preprocesamiento o de modelo y seguí su estado en vivo. "
    "El orquestador levanta la primera que encuentre en espera."
)

TAB_COLA, TAB_NUEVA = "Cola", "Encolar tarea"

# Desde otra página (Modelos, Mensajes) se pide saltar al formulario con
# `_jump_to_encolar` (ver `components/tasks.prefill_task`): la pestaña se elige
# por su key antes de dibujarla. Con la key, las pestañas guardan cuál está
# abierta y switchear reejecuta la página.
if st.session_state.pop("_jump_to_encolar", False):
    st.session_state["tareas_tab"] = TAB_NUEVA
tab_cola, tab_nueva = st.tabs([TAB_COLA, TAB_NUEVA], key="tareas_tab", on_change="rerun")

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
                icon=":material/inbox:",
            )
            return

        mostrar_aviso("aviso_cola")

        en_cluster_n = sum(1 for r in runs if espera_en_cluster(r))
        cards = [
            ("blue", "hourglass_empty", "En espera", sum(1 for r in runs if r["status_r"] == "READY")),
            ("orange", "play_circle", "Ejecutando", sum(1 for r in runs if r["status_r"] == "RUNNING")),
            ("violet", "dns", "En el cluster", en_cluster_n),
            ("red", "error", "Con error o cortadas",
             sum(1 for r in runs if r["status_r"] in ("ERROR", "INTERRUPTED")) - en_cluster_n),
            ("green", "check_circle", "Terminadas",
             sum(1 for r in runs if r["status_r"] not in ESTADOS_ACTIVOS)),
        ]
        # El valor en la key: la tarjeta cuyo número cambia vuelve a entrar.
        for i, (col, (color, icon, label, value)) in enumerate(zip(st.columns(5), cards)):
            with col:
                metric_card(f"tarjeta_cola_{i}_v{value}", color, icon, label, value)

        ocultar_terminadas = st.toggle(
            "Ocultar tareas terminadas",
            value=True,
            key="cola_ocultar_terminadas",
            help="Muestra sólo las que están en espera, ejecutando, con error o interrumpidas.",
        )
        # Las que acaban de cambiar de estado (terminaron, fallaron) se avisan
        # y quedan visibles un rato aunque se oculten las terminadas.
        now = time.time()
        previous = st.session_state.get("_cola_estados", {})
        st.session_state["_cola_estados"] = {r["id_r"]: r["status_r"] for r in runs}
        changed = st.session_state.setdefault("_cola_recien", {})
        for r in runs:
            before = previous.get(r["id_r"])
            if before in ("READY", "RUNNING") and r["status_r"] in ("FINISHED", "ERROR"):
                changed[r["id_r"]] = now
                title = r.get("desc_r") or f"Tarea {r['id_r']}"
                if r["status_r"] == "FINISHED":
                    st.toast(f"**#{r['id_r']}** terminó: {title}", icon=":material/check_circle:")
                else:
                    st.toast(f"**#{r['id_r']}** falló: {title}", icon=":material/error:")
        recent = {i for i, at in changed.items() if now - at < JUST_CHANGED_SECS}

        runs_a_mostrar = (
            [r for r in runs if r["status_r"] in ESTADOS_ACTIVOS or r["id_r"] in recent]
            if ocultar_terminadas else runs
        )
        if not runs_a_mostrar:
            st.caption("No hay tareas activas ahora mismo.")
            return

        redes_cola = cargar_redes()
        # Las que esperan el cluster pueden ser cientos (una grilla entera) y son
        # todas iguales: van en un grupo aparte, cerrado. Las demás, primero.
        waiting = [r for r in runs_a_mostrar if espera_en_cluster(r)]
        others = [r for r in runs_a_mostrar if not espera_en_cluster(r)]
        _paged_cards(others, "cola_limite", redes_cola, recent)

        if waiting:
            # Con `on_change="rerun"`, `.open` dice si está abierto: cerrado, sus
            # tarjetas ni se arman (con cientos, es lo que más pesa del refresco).
            group = st.expander(f"{len(waiting)} esperando el cluster", icon=":material/dns:",
                                key="cola_cluster_abierto", on_change="rerun")
            if group.open:
                with group:
                    _paged_cards(waiting, "cola_cluster_limite", redes_cola, recent)

    panel_cola()

    st.space("medium")
    st.subheader(":blue[:material/receipt_long:] Log de una tarea")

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
            etiquetas_run[r["id_r"]] = f"#{r['id_r']} · {titulo} · {r['status_r'].lower()}"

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
    snapshots = fetch("/snapshots")[0] or []
    pipelines = fetch("/preprocessing/pipelines")[0] or []
    instancias = fetch("/model-instances")[0] or []
    idiomas_disponibles, IDIOMA_SIN_DETECTAR = cargar_idiomas()
    redes = cargar_redes()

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
        "foros": [f["id_f"] for red in redes for f in red["foros"]],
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
            icon=":material/warning:",
        )

    # Tres bloques en el orden en que la tarea usa cada cosa, con los colores
    # de la receta de Tópicos: datos (celeste), preprocesamiento (ámbar),
    # modelo (violeta).
    # ── 1 · Datos ──
    with st.container(border=True):
        st.markdown(":blue-badge[:material/database: 1 · Datos] **Qué mensajes entran**")
        # Snapshot y rango de fechas definen el scope del run: el conteo de abajo
        # se actualiza a medida que se tocan.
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
                    ":orange[:material/warning:] Sin snapshot la tarea no es reproducible: si "
                    "el scraper trae mensajes nuevos, otra corrida con los mismos filtros no "
                    "ve el mismo corpus. Los snapshots se crean en la página Snapshots."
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
                placeholder="Todos",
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

        # Las fuentes son scope igual que el idioma. None = no se descartó nada.
        included_forums = selector_fuentes(redes, "nueva_tarea")
        no_sources = included_forums is not None and not included_forums

        # Se arma una sola vez: lo usan el conteo y `params_r`, y con dos copias el
        # número de acá podría dejar de describir al run que se encola.
        language_filters = params_de_probabilidad(prob_range)
        if selected_languages:
            language_filters["idiomas"] = list(selected_languages)

        if f_inicio and f_fin and f_inicio > f_fin:
            st.error("'Desde' no puede ser posterior a 'Hasta'.")
        elif no_sources:
            st.warning(
                "No hay ninguna fuente incluida: la tarea no tendría mensajes. "
                "Incluí al menos un foro.",
                icon=":material/warning:",
            )
        else:
            query_params = {
                k: v for k, v in {
                    "fecha_inicio": f_inicio.isoformat() if f_inicio else None,
                    "fecha_fin": f_fin.isoformat() if f_fin else None,
                    "id_ss": id_ss,
                    **language_filters,
                    "foros": included_forums,
                }.items()
                if v is not None
            }
            # `doseq`: `idiomas` y `foros` son listas y la API las espera repetidas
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
                if included_forums is not None:
                    filtros.append("de las fuentes incluidas")
                detalle = " y ".join(filtros) if filtros else "(sin filtros)"
                # El número en la key: cuando un filtro lo cambia, la badge es
                # nueva y entra con un salto (ver MOVIMIENTO_CSS).
                with st.container(key=f"conteo_v{conteo['cantidad']}"):
                    st.markdown(f":blue-badge[:material/forum: {conteo['cantidad']:,} mensajes] "
                                f":gray[{alcance} {detalle}]")

    # ── 2 · Preprocesamiento ──
    with st.container(border=True):
        st.markdown(":orange-badge[:material/cleaning_services: 2 · Preprocesamiento] "
                    "**Cómo se limpia el texto**")
        id_pp = st.selectbox(
            "Pipeline de preprocesamiento",
            options=list(etiquetas_pp),
            format_func=lambda i: etiquetas_pp.get(i, str(i)),
            help="Con qué receta se limpia el texto. Es obligatorio.",
            key="nueva_tarea_id_pp",
        )
        if id_pp is not None:
            item = next((x for x in pipelines if x["id_pp"] == id_pp), None)
            if item and item.get("desc_pp"):
                st.caption(item["desc_pp"])

    # ── 3 · Modelo ──
    with st.container(border=True):
        st.markdown(":violet-badge[:material/model_training: 3 · Modelo] **Qué se corre**")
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
                    st.info("Esta instancia nunca fue entrenada: se va a generar un run de "
                            "entrenamiento.", icon=":material/lightbulb:")
                    is_training_r = True
                else:
                    st.info("Esta instancia ya fue entrenada: se va a generar un run de inferencia.",
                            icon=":material/lightbulb:")
                    entreno = inst_obj.get("run_entrenamiento")
                    if inst_obj.get("modelo_en_pc"):
                        st.caption(
                            f"El modelo (de la tarea #{entreno}) está en tu PC. Si la corrés en "
                            "el cluster, los pasos incluyen subirlo."
                        )
                    elif inst_obj.get("entrenada_en_cluster"):
                        st.caption(
                            f"El modelo (de la tarea #{entreno}) está en el cluster. Para correrla "
                            f"en tu PC, primero traelo desde la tarjeta de la tarea #{entreno}."
                        )
                    is_training_r = False

    # ── Nombre, destino y encolar ──
    col_name, col_cluster = st.columns([3, 1], vertical_alignment="bottom")
    desc_r = col_name.text_input(
        "Nombre de la tarea",
        placeholder="ej. BERTopic sobre el corpus 2020-2026",
        help="Obligatorio: es lo único que identifica a la tarea en la lista.",
        key="nueva_tarea_desc",
    )
    for_cluster = col_cluster.toggle(
        "Ejecutar en el cluster",
        key="nueva_tarea_cluster",
        help=(
            "El orquestador local no la toma: queda esperando en la cola, y su "
            "tarjeta muestra los pasos para correrla en el cluster e importar el "
            "resultado."
        ),
    )

    encolar = st.button("Encolar", icon=":material/play_arrow:", type="primary", width="stretch")

    if encolar:
        if not desc_r.strip():
            st.error("El nombre de la tarea es obligatorio.")
        elif f_inicio and f_fin and f_inicio > f_fin:
            st.error("'Desde' no puede ser posterior a 'Hasta'.")
        elif no_sources:
            st.error("Incluí al menos un foro: sin fuentes la tarea no tendría mensajes.")
        else:
            params_r = {}
            if f_inicio:
                params_r["fecha_inicio"] = f_inicio.isoformat()
            if f_fin:
                params_r["fecha_fin"] = f_fin.isoformat()
            params_r.update(language_filters)
            if included_forums is not None:
                params_r["foros"] = included_forums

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
                        f"**{desc_r.strip()}** quedó lista para el cluster como tarea "
                        f"#{resultado['id_r']}. En la pestaña 'Cola', su tarjeta "
                        "tiene los pasos: empezá por 'Preparar archivos'.",
                        icon=":material/check_circle:",
                    )
                else:
                    st.success(
                        f"**{desc_r.strip()}** quedó encolada como tarea #{resultado['id_r']}. "
                        "Mirala en la pestaña 'Cola': el orquestador la levanta en su próximo ciclo.",
                        icon=":material/check_circle:",
                    )
