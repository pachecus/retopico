"""
Página: Evolución de tópicos (EXPERIMENTO).

Sigue cómo nacen, crecen, se dividen, se fusionan y desaparecen los temas de una
ventana de tiempo a la otra. Cada run de modelo (una ventana) tiene sus propios
tópicos y nada los conecta con los de otro run: esta página los vincula, sin
importar el modelo, y deja ver el resultado por hilo (un tema seguido en el
tiempo), por foro y red social, como flujo entre ventanas, como eventos y por
ventana.

Tres pestañas:

- **Analizar**: se eligen los runs (o una serie) y la API calcula el análisis
  (`POST /evolucion/analizar`, de solo lectura, con `lib/topic_evolution`).
- **Series**: las series creadas desde acá, con el avance de sus tareas.
- **Nueva serie**: un mismo modelo sobre ventanas de N días que se superponen M
  días. Vista previa de las ventanas y sus mensajes, y después se crean las tareas
  (`POST /evolucion/series`), locales o para el cluster.

Los colores tienen el significado del resto de la app: violeta lo que se vincula
por parecido (hilos, vínculos), celeste los datos y las palabras, ámbar los
mensajes, verde y rojo lo que nace y lo que muere.
"""

import json
import os
import re
import sys
import time
from datetime import date

import pandas as pd
import streamlit as st

# Asegurar que components/ esté en el path cuando se corre desde pages/
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from components import evolucion as ev
from components.api import fetch
from components.cluster import ESTADO_EN_CLUSTER
from components.colores import color_tema
from components.language import cargar_idiomas
from components.sidebar import render_sidebar
from components.ui import ESTADO_LEGIBLE, con_miles, numero

st.set_page_config(
    page_title="Evolución · ReTópico",
    page_icon="static/retopico_icono.svg",
    layout="wide",
    initial_sidebar_state="expanded",
)

# Calcular puede tardar: la primera lectura de la base de cada run es en frío.
TIMEOUT_ANALISIS = 900
# Una ventana con menos mensajes que esto, o con menos de la mitad que la mediana
# de la serie, da tópicos poco comparables: se avisa en la vista previa.
MINIMO_DE_MENSAJES = 500
# Cada cuánto se refresca sola la pestaña Series, y cuánto queda marcada como
# «recién terminada» una ventana (el salto con el anillo), como en Tópicos.
REFRESCO_SERIES = "10s"
RECIEN_SEGUNDOS = 12

# El movimiento propio de la página. Lo común (las tarjetas que entran, el latido
# de lo que corre, el salto de lo que termina) está en components/ui.py; acá:
# - las tarjetas de cada fila entran escalonadas: sus keys terminan en `_e<i>`;
# - el mapa de hilos se revela de izquierda a derecha, en el sentido del tiempo.
#   Su key lleva lo que cambia el mapa: con otro orden o más hilos, se revela de
#   nuevo; sin cambios, queda quieto.
EVOLUCION_CSS = """
<style>
[class*="st-key-tarjeta_"][class*="_e1"] { animation-delay: .06s; }
[class*="st-key-tarjeta_"][class*="_e2"] { animation-delay: .12s; }
[class*="st-key-tarjeta_"][class*="_e3"] { animation-delay: .18s; }
[class*="st-key-tarjeta_"][class*="_e4"] { animation-delay: .24s; }
@keyframes rt-revelar { from { clip-path: inset(0 100% 0 0); } to { clip-path: inset(0 0 0 0); } }
[class*="st-key-mapa_hilos_"] { animation: rt-revelar 1.2s cubic-bezier(.3, .7, .2, 1) .25s both; }
@media (prefers-reduced-motion: reduce) {
    [class*="st-key-mapa_hilos_"] { animation: none !important; }
}
</style>
"""

render_sidebar()
st.html(EVOLUCION_CSS)
if aviso := st.session_state.pop("_evo_toast", None):
    st.toast(aviso, icon=":material/check:")

st.title("Evolución de tópicos")
st.caption(
    ":violet-badge[:material/science: experimento] Cómo cambian los temas de una ventana de tiempo a la "
    "siguiente: cuáles aparecen, cuáles crecen, cuáles se apagan, cuáles se dividen o se juntan."
)
with st.expander("Cómo leer esta página", icon=":material/menu_book:"):
    st.markdown(
        "**En simple.** El modelo se corre por separado sobre cada **ventana** de tiempo (por ejemplo, 6 días) "
        "y cada vez sale una lista de tópicos nueva, sin relación con la anterior. Esta página los **empareja**: "
        "dos tópicos de ventanas seguidas son «el mismo tema» si hablan con palabras parecidas (y, si las "
        "ventanas se superponen, si comparten mensajes). Un tema seguido de ventana en ventana es un **hilo**.\n\n"
        "- :green[**Nace**]: un tema que no estaba en la ventana anterior. :red[**Muere**]: uno que no sigue en "
        "la siguiente.\n"
        "- **Se divide**: un tema pasa a ser dos o más. **Se fusiona**: varios se juntan en uno.\n"
        "- **Sin tópico**: los mensajes que el modelo no pudo ubicar en ningún tema. No se emparejan.\n"
        "- Si un tema falta una ventana y vuelve, sigue siendo el mismo hilo (se cambia con *Ventanas que un "
        "tema puede faltar*).\n\n"
        "**Ventanas superpuestas.** Con 6 días y 3 de superposición, cada ventana empieza 3 días después que la "
        "anterior y cada día cae en dos. Da continuidad (un tema que cruza el borde de una ventana queda entero "
        "en otra), pero también la infla: dos ventanas que comparten la mitad de los mensajes se parecen en "
        "parte por eso. Por eso los volúmenes cuentan cada mensaje **una sola vez**, y el análisis se compara "
        "con la **misma serie sin superposición** (tomando una ventana sí y una no). Los números de arriba del "
        "análisis son los de la serie completa, con superposición.\n\n"
        "**Qué hay que mirar con cuidado.** Todas las ventanas tienen que correrse con la **misma configuración** "
        "del modelo: si cambia, cambia cuántos tópicos salen y los «nacimientos» y «muertes» son un efecto de "
        "eso. La página avisa cuando lo detecta."
    )

runs, err_runs = fetch("/runs")
if err_runs:
    st.error(f"No se pudo leer la lista de tareas: {err_runs}", icon=":material/error:")
    st.stop()
series, err_series = fetch("/evolucion/series")
if err_series:
    st.warning(f"No se pudieron leer las series: {err_series}", icon=":material/warning:")
    series = []


def _inicio(run: dict) -> str:
    return (run.get("params_r") or {}).get("fecha_inicio") or ""


def _etiqueta_run(run: dict) -> str:
    p = run.get("params_r") or {}
    periodo = f"{p['fecha_inicio']} a {p['fecha_fin']}" if p.get("fecha_inicio") and p.get("fecha_fin") else "sin fechas"
    return f"#{run['id_r']} · {run.get('desc_r') or 'sin nombre'} · {periodo}"


def _terminadas_de(serie: dict) -> list[int]:
    return [t["id_r"] for t in serie["tareas"] if t["status_r"] == "FINISHED"]


def _cargar_serie_en_analisis(nombre: str) -> None:
    serie = next((s for s in series if s["nombre"] == nombre), None)
    if serie:
        st.session_state["evo_runs"] = _terminadas_de(serie)


def _cargar_serie_elegida() -> None:
    nombre = st.session_state.get("evo_serie_elegida")
    if nombre:
        _cargar_serie_en_analisis(nombre)


def _payload_de_serie(nombre: str, config: dict, cluster: bool, solo_primera: bool) -> dict:
    return {
        "nombre": nombre, "inicio": config["inicio"], "fin": config["fin"], "largo": config["largo"],
        "superposicion": config["superposicion"], "id_mdl": config["id_mdl"], "params_mi": config["params_mi"],
        "id_pp": config["id_pp"], "id_ss": config["id_ss"], "idiomas": config["idiomas"] or None,
        "cluster": cluster, "solo_primera": solo_primera,
    }


def _clave(texto: str) -> str:
    """Un nombre de serie apto para la key de un widget (y su clase CSS)."""
    return re.sub(r"[^0-9a-zA-Z_]+", "_", texto)


def _fila_de_tarjetas(prefijo: str, tarjetas: list[tuple]) -> None:
    """Como `ui.metric_row`, con una nota en gris abajo del número. Cada tarjeta es
    `(color, ícono, título, valor, ayuda, nota)`; ayuda y nota pueden ser None. Las
    keys terminan en `_e<i>`: así entran escalonadas (EVOLUCION_CSS)."""
    for i, (col, (color, icono, titulo, valor, ayuda, nota)) in enumerate(zip(st.columns(len(tarjetas)), tarjetas)):
        with col.container(border=True, height="stretch", key=f"tarjeta_{prefijo}_e{i}"):
            st.markdown(f":{color}[:material/{icono}:] {titulo}", help=ayuda)
            st.metric(titulo, valor, label_visibility="collapsed")
            if nota:
                st.caption(nota)


def _estado(tarea: dict) -> str:
    """El estado legible, con el «en el cluster» de Tareas y Grid search."""
    clave = ESTADO_EN_CLUSTER if tarea.get("cluster") and tarea["status_r"] == "INTERRUPTED" else tarea["status_r"]
    return ESTADO_LEGIBLE.get(clave, (tarea["status_r"].lower(), "gray"))[0]


tab_analizar, tab_series, tab_nueva = st.tabs(["Analizar", "Series", "Nueva serie"])

# ══════════════════════════════════════════════════════════════════════════════
# SERIES (va antes que Analizar en el código: Analizar corta con `return`, y el
# botón «Analizar» de acá tiene que cargar los runs antes de que se dibuje el
# selector de allá).
# ══════════════════════════════════════════════════════════════════════════════
def _ventanas_recien_cambiadas(tareas: list[dict]) -> set[int]:
    """Las tareas que pasaron a terminada o a error hace menos de RECIEN_SEGUNDOS,
    vistas desde esta sesión: la primera vez que se ve una serie no hay nada recién."""
    previos = st.session_state.setdefault("evo_estados_previos", {})
    cuando = st.session_state.setdefault("evo_recien", {})
    ahora = time.time()
    for t in tareas:
        antes = previos.get(t["id_r"])
        if antes is not None and antes != t["status_r"] and t["status_r"] in ("FINISHED", "ERROR"):
            cuando[t["id_r"]] = ahora
        previos[t["id_r"]] = t["status_r"]
    return {id_r for id_r, momento in cuando.items() if ahora - momento < RECIEN_SEGUNDOS}


@st.fragment(run_every=REFRESCO_SERIES)
def _series() -> None:
    """Las series con el avance de sus ventanas. Se refresca sola: la que corre late
    y la que termina entra con un salto y un anillo (verde, o rojo si dio error)."""
    actuales, err = fetch("/evolucion/series")
    if err:
        st.warning(f"No se pudieron leer las series: {err}", icon=":material/warning:")
        return
    if not actuales:
        st.info("Todavía no hay series. Se crean en la pestaña **Nueva serie**.", icon=":material/inbox:")
        return
    # `topic_qtty_r` no lo escribe nadie: los tópicos salen de `topic_diversity`,
    # que el orquestador corre al terminar cada tarea (como en Grid search).
    evaluaciones, _ = fetch("/evaluations")
    topicos = {
        e["id_r"]: e["global"].get("topics")
        for e in evaluaciones or []
        if e["name_em"] == "topic_diversity" and e["status_ev"] == "FINISHED" and e.get("global")
    }
    legibles = list(ESTADO_LEGIBLE.values())
    recien = _ventanas_recien_cambiadas([t for serie in actuales for t in serie["tareas"]])

    for serie in actuales:
        clave = _clave(serie["nombre"])
        total = serie["ventanas_total"] or len(serie["tareas"])
        creadas = len(serie["tareas"])
        terminadas = serie["terminadas"]
        donde = "cluster" if serie["cluster"] else "local"
        with st.container(border=True):
            st.subheader(f":violet[:material/timeline:] {serie['nombre']}")
            st.caption(
                f"{serie['modelo'] or 'modelo ?'} · ventanas de {serie['largo']} días con {serie['superposicion']} "
                f"de superposición · {serie['config']['inicio']} a {serie['config']['fin']} · {donde}"
            )
            _fila_de_tarjetas(f"serie_{clave}", [
                ("green", "check_circle", "Terminadas", f"{terminadas} de {total}", None, None),
                ("blue", "calendar_view_week", "Creadas", f"{creadas} de {total}", None, None),
                ("red", "error", "Con error", serie["estados"].get("ERROR", 0), None, None),
            ])
            st.progress(terminadas / total if total else 0.0, text=f"{terminadas} de {total} ventanas terminadas")

            # Una badge por ventana, con los colores de estado de Tareas.
            with st.container(horizontal=True, gap="small", key=f"ventanas_serie_{clave}"):
                for t in serie["tareas"]:
                    estado = (ESTADO_EN_CLUSTER if t.get("cluster") and t["status_r"] == "INTERRUPTED"
                              else t["status_r"])
                    texto, color = ESTADO_LEGIBLE.get(estado, (t["status_r"].lower(), "gray"))
                    key = f"estado_{clave}_{t['id_r']}_{t['status_r']}" + ("_recien" if t["id_r"] in recien else "")
                    st.container(key=key, width="content").markdown(
                        f":{color}-badge[V{t['ventana']}]",
                        help=f"{t['desde']} a {t['hasta']} · {texto} · tarea #{t['id_r']}",
                    )

            with st.expander("Tareas", icon=":material/list:"):
                max_topicos = max((topicos.get(t["id_r"]) or t.get("topic_qtty_r") or 0 for t in serie["tareas"]),
                                  default=0)
                st.dataframe(
                    [
                        {"Ventana": f"V{t['ventana']}", "Desde": t["desde"], "Hasta": t["hasta"],
                         "Estado": [_estado(t)], "Tópicos": topicos.get(t["id_r"]) or t.get("topic_qtty_r"),
                         "Tarea": f"#{t['id_r']}"}
                        for t in serie["tareas"]
                    ],
                    column_config={
                        "Estado": st.column_config.MultiselectColumn(
                            options=[texto for texto, _ in legibles],
                            color=[color_tema()[color] for _, color in legibles]),
                        "Tópicos": st.column_config.ProgressColumn(
                            format="%d", min_value=0, max_value=max(max_topicos, 1), color="blue",
                            help="Relativo a la ventana de la serie que dio más tópicos."),
                    },
                    width="stretch", hide_index=True,
                )
                st.caption("El detalle de cada tarea (log, progreso, pasos del cluster) está en la página **Tareas**.")

            b1, b2 = st.columns(2)
            if b1.button("Analizar esta serie", icon=":material/insights:", key=f"evo_analizar_{clave}",
                         disabled=terminadas < 2, width="stretch",
                         help="Carga sus ventanas terminadas en la pestaña Analizar." if terminadas >= 2
                         else "Hacen falta al menos dos ventanas terminadas."):
                st.session_state["evo_runs"] = _terminadas_de(serie)
                st.session_state["_evo_toast"] = f"Las ventanas de «{serie['nombre']}» quedaron elegidas en Analizar."
                # El selector de Analizar está fuera de este fragment: hace falta la página entera.
                st.rerun(scope="app")
            if creadas < total:
                if b2.button(f"Crear las {total - creadas} ventanas que faltan", icon=":material/playlist_add:",
                             key=f"evo_resto_{clave}", width="stretch",
                             help="Misma configuración que la primera. Conviene esperar a que la primera termine bien."):
                    respuesta, err = fetch(
                        "/evolucion/series", method="POST",
                        payload=_payload_de_serie(serie["nombre"], serie["config"], serie["cluster"], False),
                    )
                    if err:
                        st.error(err, icon=":material/error:")
                    else:
                        st.session_state["_evo_toast"] = f"Se crearon {respuesta['creadas']} tareas."
                        st.rerun(scope="app")


with tab_series:
    _series()

# ══════════════════════════════════════════════════════════════════════════════
# NUEVA SERIE
# ══════════════════════════════════════════════════════════════════════════════
with tab_nueva:
    st.caption(
        "Una serie es **un mismo modelo, con los mismos parámetros**, entrenado sobre cada ventana. Se crea una "
        "instancia y una tarea de entrenamiento por ventana (una instancia se entrena una sola vez)."
    )
    modelos = fetch("/models")[0] or []
    instancias = fetch("/model-instances")[0] or []
    snapshots = fetch("/snapshots")[0] or []
    pipelines = fetch("/preprocessing/pipelines")[0] or []
    idiomas_disponibles, _ = cargar_idiomas()

    # Bloques numerados con los colores de Grid search: modelo violeta, datos
    # celeste, preprocesamiento ámbar, el resultado verde.
    # ── 1 · Modelo ──
    bloque = st.container(border=True)
    bloque.markdown(":violet-badge[:material/model_training: 1 · Modelo] **Qué se entrena en cada ventana**")
    c1, c2 = bloque.columns(2)
    nombre = c1.text_input("Nombre de la serie", placeholder="ej. covid 2020 6-3", key="evo_nueva_nombre",
                           help="Identifica a la serie: las instancias se llaman serie-<nombre>-v01, v02…")
    etiquetas_mdl = {m["id_mdl"]: m["name_mdl"] for m in modelos}
    id_mdl = c2.selectbox("Modelo", list(etiquetas_mdl), format_func=lambda i: etiquetas_mdl.get(i, str(i)),
                          key="evo_nueva_id_mdl")
    de_este_modelo = {i["id_mi"]: i for i in instancias if i["id_mdl"] == id_mdl}
    copiar = bloque.selectbox(
        "Copiar los parámetros de", [None, *de_este_modelo], key="evo_nueva_copiar",
        format_func=lambda i: "Los valores por defecto del modelo" if i is None
        else de_este_modelo.get(i, {}).get("name_mi", str(i)),
    )
    if copiar is not None and copiar in de_este_modelo:
        base = de_este_modelo[copiar]["params_mi"] or {}
    else:
        esquema = next((m["params_mdl"] for m in modelos if m["id_mdl"] == id_mdl), None) or {}
        base = {k: v["default"] for k, v in (esquema.get("properties") or {}).items() if "default" in v}
    # El texto se reinicia cuando cambia de dónde se copian los parámetros.
    origen = (id_mdl, copiar)
    if st.session_state.get("evo_nueva_origen") != origen:
        st.session_state["evo_nueva_origen"] = origen
        st.session_state["evo_nueva_params"] = json.dumps(base, ensure_ascii=False, indent=2)
    texto_params = bloque.text_area("Parámetros (JSON)", key="evo_nueva_params", height=220,
                                    help="Los mismos para todas las ventanas. Se validan contra el esquema del modelo.")
    try:
        params_mi = json.loads(texto_params or "{}")
        if not isinstance(params_mi, dict):
            raise ValueError("tiene que ser un objeto")
    except ValueError as e:
        params_mi = None
        bloque.caption(f":red[Los parámetros no son un JSON válido: {e}]")

    # ── 2 · Datos ──
    bloque = st.container(border=True)
    bloque.markdown(":blue-badge[:material/database: 2 · Datos] **Qué período y cómo se corta en ventanas**")
    c1, c2, c3, c4 = bloque.columns(4)
    inicio = c1.date_input("Desde", value=date(2020, 3, 2), key="evo_nueva_inicio", format="DD/MM/YYYY")
    fin = c2.date_input("Hasta", value=date(2020, 3, 31), key="evo_nueva_fin", format="DD/MM/YYYY")
    largo = c3.number_input("Largo de la ventana (días)", 1, 90, 6, key="evo_nueva_largo")
    superposicion = c4.number_input(
        "Superposición (días)", 0, 89, 3, key="evo_nueva_superposicion",
        help="Días que comparte cada ventana con la siguiente. La mitad del largo hace que cada día caiga en dos "
             "ventanas. 0 = ventanas contiguas.",
    )
    if superposicion >= largo:
        bloque.caption(":red[La superposición tiene que ser menor que el largo.]")
    else:
        bloque.caption(f"Cada ventana empieza {largo - superposicion} día(s) después que la anterior.")
    c1, c2 = bloque.columns(2)
    etiquetas_snap = {s["id_ss"]: f"{s['name_ss']} ({numero(s['msg_qtty_ss'])} mensajes)" for s in snapshots}
    id_ss = c1.selectbox(
        "Snapshot", [None, *etiquetas_snap], key="evo_nueva_id_ss",
        format_func=lambda i: "Corpus completo (sin snapshot)" if i is None else etiquetas_snap.get(i, str(i)),
        help="Un snapshot fija el corte del corpus y hace la serie reproducible.",
    )
    idiomas = c2.multiselect("Idioma(s)", idiomas_disponibles, default=["es"] if "es" in idiomas_disponibles else [],
                             key="evo_nueva_idiomas", help="Vacío = todos.")

    # ── 3 · Preprocesamiento y ejecución ──
    bloque = st.container(border=True)
    bloque.markdown(":orange-badge[:material/cleaning_services: 3 · Preprocesamiento] **Cómo y dónde se corre**")
    c1, c2 = bloque.columns(2)
    etiquetas_pp = {p["id_pp"]: p["name_pp"] for p in pipelines}
    id_pp = c1.selectbox("Pipeline", list(etiquetas_pp), format_func=lambda i: etiquetas_pp.get(i, str(i)),
                         key="evo_nueva_id_pp")
    with c2:
        en_cluster = st.toggle(
            "Ejecutar en el cluster", value=False, key="evo_nueva_cluster",
            help="Desmarcado: el orquestador local las toma de a una, en orden. Marcado: quedan esperando el "
                 "resultado del cluster y cada tarjeta de la página Tareas tiene los pasos.",
        )
        solo_primera = st.toggle(
            "Crear solo la primera ventana", value=True, key="evo_nueva_solo_primera",
            help="Para probar el preprocesamiento y el modelo antes de encolar el resto. Las demás se crean después "
                 "desde la pestaña Series.",
        )

    # ── 4 · Ventanas ──
    consulta = {
        "inicio": inicio.isoformat(), "fin": fin.isoformat(), "largo": int(largo),
        "superposicion": int(superposicion), "id_ss": id_ss, "idiomas": idiomas or None,
    }
    bloque = st.container(border=True)
    bloque.markdown(":green-badge[:material/calendar_view_week: 4 · Ventanas] **Cuántas salen y cuántos mensajes "
                    "tiene cada una**")
    if bloque.button("Vista previa", icon=":material/visibility:", disabled=superposicion >= largo,
                     key="evo_nueva_ver"):
        with st.spinner("Contando los mensajes de cada ventana…"):
            previa, err = fetch("/evolucion/series/vista-previa", method="POST", payload=consulta)
        if err:
            st.session_state.pop("evo_nueva_previa", None)
            bloque.error(err, icon=":material/error:")
        else:
            st.session_state["evo_nueva_previa"] = (consulta, previa)

    guardada = st.session_state.get("evo_nueva_previa")
    if guardada:
        consulta_previa, previa = guardada
        if consulta_previa != consulta:
            bloque.warning("Cambiaron las fechas, las ventanas o el corpus desde la vista previa: volvé a pedirla.",
                           icon=":material/refresh:")
        else:
            tabla = pd.DataFrame(previa["ventanas"])
            mediana = float(tabla["mensajes"].median()) if len(tabla) else 0.0
            chicas = tabla[(tabla["mensajes"] < MINIMO_DE_MENSAJES) | (tabla["mensajes"] < mediana / 2)]
            bloque.markdown(
                f":green-badge[{len(tabla)} ventanas] de {largo} días, cada una {previa['paso']} día(s) después "
                f"que la anterior; la última termina el {previa['cubre_hasta']}."
            )
            if not chicas.empty:
                bloque.warning(
                    f"{len(chicas)} ventana(s) con pocos mensajes (menos de {numero(MINIMO_DE_MENSAJES)} o menos de "
                    "la mitad de la mediana): sus tópicos van a ser pocos y poco comparables.",
                    icon=":material/warning:",
                )
            c1, c2 = bloque.columns([3, 2])
            with c1:
                st.html(ev.linea_de_ventanas(previa["ventanas"], minimo=MINIMO_DE_MENSAJES))
                st.caption("Cada barra es una ventana sobre el calendario (una raya por día); más tinta, más "
                           "mensajes. En ámbar, las que quedan chicas.")
            c2.dataframe(
                con_miles(tabla.rename(columns={"ventana": "Ventana", "desde": "Desde", "hasta": "Hasta",
                                                "mensajes": "Mensajes"}), ["Mensajes"]),
                width="stretch", hide_index=True, height=240,
            )

            listo = bool(nombre.strip()) and params_mi is not None and id_mdl is not None and id_pp is not None
            if not nombre.strip():
                st.caption("Poné un nombre a la serie para poder crearla.")
            cuantas = 1 if solo_primera else len(tabla)
            destino = "mandarlas al cluster" if en_cluster else "encolarlas en la PC"
            if cuantas == 1:
                destino = "mandarla al cluster" if en_cluster else "encolarla en la PC"
            if st.button(f"Crear {cuantas} tarea{'s' if cuantas != 1 else ''} y {destino}",
                         icon=":material/rocket_launch:", type="primary", disabled=not listo, width="stretch",
                         key="evo_nueva_crear"):
                payload = {
                    **consulta, "nombre": nombre.strip(), "id_mdl": id_mdl, "params_mi": params_mi,
                    "id_pp": id_pp, "cluster": en_cluster, "solo_primera": solo_primera,
                }
                respuesta, err = fetch("/evolucion/series", method="POST", payload=payload)
                if err:
                    st.error(err, icon=":material/error:")
                else:
                    ids = ", ".join(f"#{t['id_r']}" for t in respuesta["tareas"])
                    extra = (f" Cuando termine bien, las {respuesta['faltan']} restantes se crean desde la pestaña "
                             "**Series**." if respuesta["faltan"] else "")
                    st.success(f"Serie **{respuesta['nombre']}**: {respuesta['creadas']} tarea(s) creada(s) ({ids})."
                               + extra, icon=":material/check:")


# ══════════════════════════════════════════════════════════════════════════════
# ANALIZAR
# ══════════════════════════════════════════════════════════════════════════════
def _analizar() -> None:
    terminadas = sorted(
        (r for r in runs if r["tipo"] == "modelo" and r["status_r"] == "FINISHED" and _inicio(r)),
        key=lambda r: (_inicio(r), r["id_r"]),
    )
    if len(terminadas) < 2:
        st.info(
            "Hacen falta al menos **dos runs de modelo terminados**, de períodos distintos, para ver cómo "
            "evolucionan los temas. Una serie se crea en la pestaña **Nueva serie**.",
            icon=":material/hourglass_empty:",
        )
        return

    opciones = {r["id_r"]: r for r in terminadas}
    # Lo que haya quedado elegido y ya no esté terminado (o no exista) rompería el multiselect.
    if "evo_runs" in st.session_state:
        st.session_state["evo_runs"] = [i for i in st.session_state["evo_runs"] if i in opciones]

    analizables = [s["nombre"] for s in series if len(_terminadas_de(s)) >= 2]
    if analizables:
        st.selectbox(
            "Cargar una serie", [None, *analizables], key="evo_serie_elegida", on_change=_cargar_serie_elegida,
            format_func=lambda n: "Elegir…" if n is None else n,
            help="Pone en la lista de abajo las ventanas terminadas de la serie.",
        )
    seleccion = st.multiselect(
        "Runs de la serie, en cualquier orden (se ordenan por fecha)",
        options=list(opciones),
        format_func=lambda i: _etiqueta_run(opciones[i]) if i in opciones else f"#{i}",
        key="evo_runs",
        help="Un run por ventana, con la misma configuración del modelo. Solo aparecen los runs de modelo terminados.",
    )

    with st.expander("Parámetros del análisis", icon=":material/tune:"):
        c1, c2, c3 = st.columns(3)
        metodo = c1.radio(
            "Cómo se emparejan", ["combinado", "palabras"], key="evo_metodo",
            format_func={"combinado": "Palabras y mensajes", "palabras": "Solo palabras"}.get,
            help="Con ventanas superpuestas, «Palabras y mensajes» suma los mensajes que comparten dos ventanas, "
                 "que es una medida exacta. Entre ventanas que no se pisan las dos opciones dan lo mismo.",
        )
        umbral = c2.slider(
            "Parecido mínimo para ser el mismo tema", 0.10, 0.90, 0.30, 0.05, key="evo_umbral",
            help="Más alto: se exige más parecido, hay menos vínculos y más temas nacen y mueren.",
        )
        salto = c3.slider(
            "Ventanas que un tema puede faltar", 0, 3, 1, key="evo_salto",
            help="Con 1, un tema que falta una ventana y vuelve sigue siendo el mismo hilo. Con 0, muere y renace.",
        )
        c4, c5, c6 = st.columns(3)
        max_hilos = c4.slider("Hilos a incluir", 10, 200, 80, 10, key="evo_max_hilos",
                              help="Los de más mensajes. Los temas de una sola ventana no se muestran.")
        max_por_topico = c5.slider("Máximo de vínculos por tópico", 1, 6, 3, key="evo_k",
                                   help="Evita marañas cuando muchos tópicos se parecen entre sí.")
        filtrar_ruido = c6.toggle(
            "Descartar tópicos que son casi puro stopword", value=True, key="evo_ruido",
            help="Un tópico como «de, que, la, el…» que aparece en todas las ventanas sería el hilo más largo sin "
                 "decir nada.",
        )

    if st.button("Analizar", icon=":material/insights:", type="primary", disabled=len(seleccion) < 2,
                 key="evo_analizar"):
        with st.spinner("Leyendo los runs y emparejando los tópicos… la primera vez puede tardar un par de minutos."):
            reporte, err = fetch(
                "/evolucion/analizar", method="POST", timeout=TIMEOUT_ANALISIS,
                payload={
                    "runs": sorted(seleccion, key=lambda i: (_inicio(opciones[i]), i)),
                    "metodo": metodo, "umbral": umbral, "salto": salto, "max_por_topico": max_por_topico,
                    "filtrar_ruido": filtrar_ruido, "max_hilos": max_hilos,
                },
            )
        if err:
            st.session_state.pop("evo_reporte", None)
            st.error(f"No se pudo analizar: {err}", icon=":material/error:")
        else:
            st.session_state["evo_reporte"] = (sorted(seleccion), reporte)
    elif len(seleccion) < 2:
        st.caption("Elegí al menos dos runs para analizar.")

    guardado = st.session_state.get("evo_reporte")
    if not guardado:
        return
    runs_del_reporte, reporte = guardado
    if sorted(seleccion) != runs_del_reporte:
        st.warning("Cambió la selección de runs desde el último análisis. Lo que se ve es del anterior: volvé a "
                   "analizar.", icon=":material/refresh:")

    st.space("medium")
    _resultado(reporte)


def _resultado(reporte: dict) -> None:
    for aviso in reporte["advertencias"]:
        st.warning(aviso, icon=":material/warning:")

    resumen = reporte["resumen"]
    eventos = resumen["eventos"]
    # Identifica al análisis en las keys: con otra serie, las tarjetas y el mapa entran de nuevo.
    clave_reporte = "_".join(str(v["id_r"]) for v in reporte["ventanas"])
    geo = reporte.get("geometria")
    st.subheader(":blue[:material/monitoring:] Resumen de la serie")
    if geo:
        st.caption(
            f"Ventanas de {geo['largo']} días, cada una {geo['paso']} día(s) después que la anterior"
            + (f" ({geo['superposicion']} de superposición: estos números son con superposición)."
               if geo["superposicion"] else " (sin superposición).")
            + f" Emparejadas por {'palabras y mensajes' if reporte['config']['metodo'] == 'combinado' else 'palabras'}."
        )
    # Con superposición, abajo de lo que se infla va lo mismo sin ella (el promedio
    # de las subseries): lo inflado se ve en la tarjeta, no sólo en la tabla.
    sin = (reporte.get("comparacion") or {}).get("promedio") or {}
    nota_persistentes = (f":gray[sin superposición: {sin['proporcion_en_hilos_persistentes']:.0%}]"
                         if sin.get("proporcion_en_hilos_persistentes") is not None else None)
    nota_tasas = (f":gray[sin superposición: {sin['tasa_nace']:.0%} / {sin['tasa_muere']:.0%}]"
                  if sin.get("tasa_nace") is not None and sin.get("tasa_muere") is not None else None)
    _fila_de_tarjetas(f"evo_{clave_reporte}", [
        ("blue", "calendar_view_week", "Ventanas", resumen["ventanas"], None, None),
        ("blue", "text_fields", "Temas en total", numero(resumen["topicos"]),
         "Sin contar «sin tópico» ni los tópicos de ruido.", None),
        ("violet", "timeline", "Hilos persistentes", numero(reporte["hilos_persistentes"]),
         f"Temas que aparecen en 2 ventanas o más. El más largo dura {resumen['dias_maximo'] or '?'} días "
         f"({resumen['largo_maximo']} ventanas).", None),
        ("orange", "forum", "Mensajes en hilos persistentes", f"{resumen['proporcion_en_hilos_persistentes']:.0%}",
         "De los mensajes que cayeron en algún tema, cada uno contado una vez.", nota_persistentes),
        ("green", "swap_vert", "Nacen / mueren", f"{resumen['tasa_nace']:.0%} / {resumen['tasa_muere']:.0%}",
         f"De los temas que podían nacer (desde la 2.ª ventana) y morir (hasta la anteúltima): "
         f"{eventos['nace']} nacen y {eventos['muere']} mueren.", nota_tasas),
    ])

    comparacion = ev.tabla_de_comparacion(reporte)
    if comparacion is not None:
        st.subheader(":violet[:material/compare_arrows:] Con y sin superposición")
        st.dataframe(comparacion, width="stretch", hide_index=True)
        st.caption(
            "La misma serie tomando una ventana cada "
            f"{reporte['comparacion']['geometria']['cada']}, así no se pisan. Lo que cambia entre la primera "
            "columna y el promedio es lo que aporta la superposición: si con superposición los temas duran "
            "mucho más y nacen y mueren mucho menos, buena parte de la continuidad sale de que las ventanas "
            "comparten mensajes. Las duraciones van en días porque las ventanas de una y otra no empiezan "
            "igual de seguido. Los hilos persistentes no se comparan: la serie sin superposición tiene la "
            "mitad de ventanas."
        )
    acuerdos = ev.tabla_de_acuerdos(reporte)
    if acuerdos is not None:
        with st.expander("¿Las palabras encuentran lo mismo que los mensajes?", icon=":material/text_fields:"):
            st.dataframe(con_miles(acuerdos, ["Mensajes en común"]), width="stretch", hide_index=True)
            st.caption(
                "En cada par de ventanas que se superponen, los mensajes en común dicen con exactitud qué tópico "
                "de una es cuál de la otra. Acá se mide si las palabras solas eligen ese mismo par: si aciertan "
                "casi siempre, emparejar por palabras es confiable también donde no hay mensajes en común."
            )

    hilos = reporte["hilos"]
    if not hilos:
        st.info("Con estos parámetros no hay ningún hilo persistente: ningún tema se repite entre ventanas. "
                "Probá con un parecido mínimo más bajo.", icon=":material/search_off:")

    st.space("small")
    tab_hilo, tab_fuente, tab_flujo, tab_eventos, tab_ventanas = st.tabs(
        ["Por hilo", "Por foro y red", "Flujo entre ventanas", "Eventos", "Ventanas"]
    )

    with tab_hilo:
        if hilos:
            c1, c2, c3 = st.columns([3, 2, 2])
            orden = c1.segmented_control("Orden", list(ev.ORDENES), default="volumen", key="evo_orden",
                                         format_func={"volumen": "Volumen", "inicio": "Inicio",
                                                      "duracion": "Duración"}.get) or "volumen"
            cantidad = c2.slider("Hilos a mostrar", 5, max(5, len(hilos)), min(25, max(5, len(hilos))),
                                 key="evo_cantidad")
            valor = c3.segmented_control("Color según", ["% de la ventana", "Mensajes"], default="% de la ventana",
                                         key="evo_valor",
                                         help="El porcentaje compara ventanas de distinto tamaño; los mensajes, el "
                                              "volumen absoluto.") or "% de la ventana"
            figura = ev.mapa_de_hilos(reporte, orden, cantidad, valor == "% de la ventana")
            pct = "pct" if valor == "% de la ventana" else "n"
            with st.container(key=f"mapa_hilos_{clave_reporte}_{orden}_{cantidad}_{pct}"):
                st.plotly_chart(figura, width="stretch")
            st.caption("Cada fila es un hilo (un tema seguido en el tiempo) y cada columna una ventana. "
                       "Pasá el mouse para ver los mensajes y las palabras de esa ventana.")

            st.subheader(":violet[:material/timeline:] Un hilo en detalle")
            por_id = {h["id"]: h for h in hilos}
            elegido = st.selectbox(
                "Hilo", list(por_id), key="evo_hilo",
                format_func=lambda i: f"#{i} · {por_id[i]['etiqueta']} · {por_id[i].get('dias') or '?'} días · "
                                      f"{numero(ev.volumen(por_id[i]))} mensajes" if i in por_id else f"#{i}",
            )
            hilo = por_id[elegido]
            _fila_de_tarjetas(f"hilo_{clave_reporte}_{elegido}", [
                ("violet", "calendar_view_week", "Ventanas con el tema", hilo["largo"], None, None),
                ("violet", "date_range", "Días que cubre", hilo.get("dias") or "?", None, None),
                ("blue", "first_page", "Primera / última", f"V{hilo['primera'] + 1} / V{hilo['ultima'] + 1}",
                 None, None),
                ("gray", "hide_source", "Ventanas que falta", hilo["huecos"], None, None),
                ("orange", "forum", "Mensajes", numero(ev.volumen(hilo)),
                 "Distintos: cada mensaje contado una vez, aunque caiga en dos ventanas.", None),
            ])
            st.plotly_chart(ev.figura_de_hilo(reporte, hilo), width="stretch")
            st.dataframe(con_miles(ev.tabla_de_hilo(reporte, hilo), ["Mensajes"]), width="stretch",
                         hide_index=True)

    with tab_fuente:
        if not hilos:
            st.info("Sin hilos no hay nada que repartir.", icon=":material/search_off:")
        else:
            c1, c2 = st.columns([3, 2])
            modo = c1.segmented_control(
                "Mirar", ["hilo", "fuente"], default="hilo", key="evo_modo",
                format_func={"hilo": "Un hilo, por foro o red", "fuente": "Un foro o red, por hilo"}.get,
            ) or "hilo"
            nivel_nombre = c2.segmented_control("Nivel", ["Foro", "Red social"], default="Foro",
                                                key="evo_nivel") or "Foro"
            nivel = "foros" if nivel_nombre == "Foro" else "redes"
            if modo == "hilo":
                por_id = {h["id"]: h for h in hilos}
                elegido = st.selectbox(
                    "Hilo", list(por_id), key="evo_hilo_fuente",
                    format_func=lambda i: f"#{i} · {por_id[i]['etiqueta']} · {numero(ev.volumen(por_id[i]))} "
                                          "mensajes" if i in por_id else f"#{i}",
                )
                figura = ev.hilo_por_fuente(reporte, por_id[elegido], nivel)
                if figura is None:
                    st.info("Este hilo no tiene desglose por fuente.", icon=":material/search_off:")
                else:
                    st.plotly_chart(figura, width="stretch")
                    st.caption("De dónde vienen los mensajes del tema en cada ventana. Si la composición cambia, "
                               "el tema se mudó de un foro a otro.")
            else:
                disponibles = ev.fuentes_disponibles(reporte, nivel)
                c1, c2 = st.columns([3, 1], vertical_alignment="bottom")
                clave = c1.selectbox(
                    "Foro" if nivel == "foros" else "Red social", disponibles, key=f"evo_fuente_{nivel}",
                    format_func=lambda k: f"{k} · {numero(sum(reporte['totales'][nivel].get(k, [])))} mensajes "
                                          "por ventana, sumados",
                )
                porcentaje = c2.toggle("En %", value=True, key="evo_pct_fuente",
                                       help="Qué parte de los mensajes del foro cae en cada hilo, en cada ventana.")
                figura = ev.fuente_por_hilo(reporte, clave, nivel, en_porcentaje=porcentaje)
                if figura is None:
                    st.info("Esta fuente no tiene mensajes en la serie.", icon=":material/search_off:")
                else:
                    st.plotly_chart(figura, width="stretch")
                    st.caption("Qué temas dominan en este foro y cómo cambian de ventana en ventana (los 8 hilos con "
                               "más mensajes ahí). «Resto» agrupa lo demás: otros hilos, temas de una sola ventana, "
                               "«sin tópico» y ruido.")

    with tab_flujo:
        por_ventana = st.slider("Tópicos por ventana", 3, 25, 8, key="evo_flujo_n",
                                help="Los más grandes de cada ventana. Con más, el diagrama se vuelve ilegible.")
        figura = ev.flujo(reporte, por_ventana)
        if figura is None:
            st.info("Con estos parámetros ningún tópico grande se vincula con otro de otra ventana.",
                    icon=":material/search_off:")
        else:
            st.plotly_chart(figura, width="stretch")
            st.caption("Cada columna es una ventana. Una línea une dos tópicos que son el mismo tema, y su ancho es "
                       "el tamaño del más chico de los dos. Un tema que se divide tiene varias líneas hacia la "
                       "derecha; uno que se fusiona, varias hacia la izquierda.")

    with tab_eventos:
        minimo = st.slider("Tamaño mínimo del tema (mensajes)", 0, 500, 30, 10, key="evo_min",
                           help="Los temas muy chicos nacen y mueren todo el tiempo y tapan lo importante.")
        st.plotly_chart(ev.nacimientos_y_muertes(reporte, minimo), width="stretch")
        c1, c2 = st.columns(2)
        tipo = c1.selectbox("Qué listar", list(ev.TIPOS_DE_EVENTO), format_func=ev.TIPOS_DE_EVENTO.get,
                            key="evo_tipo")
        etiquetas = ev.etiquetas_de_ventanas(reporte)
        ventana = c2.selectbox("Ventana", [None, *range(len(etiquetas))], key="evo_ventana_evento",
                               format_func=lambda i: "Todas" if i is None
                               else (etiquetas[i] if i < len(etiquetas) else f"V{i + 1}"))
        tabla = ev.tabla_de_eventos(reporte, tipo, ventana, minimo)
        st.caption(f"{len(tabla)} tema(s) con al menos {minimo} mensajes. «Nace» no se puede saber en la primera "
                   "ventana, ni «muere» en la última.")
        st.dataframe(con_miles(tabla, ["Mensajes"]), width="stretch", hide_index=True)

    with tab_ventanas:
        st.plotly_chart(ev.composicion_de_ventanas(reporte), width="stretch")
        st.caption("Qué hay en cada ventana. Si «Sin tópico» crece, aparece algo que el modelo no sabe ubicar: "
                   "a veces es un tema nuevo todavía sin masa suficiente.")
        # El Styler de `con_miles` pasa los demás decimales a 6 cifras: el % va con una.
        st.dataframe(con_miles(ev.tabla_de_ventanas(reporte), ["Mensajes"]).format({"% sin tópico": "{:.1f}"}),
                     width="stretch", hide_index=True)


with tab_analizar:
    _analizar()
