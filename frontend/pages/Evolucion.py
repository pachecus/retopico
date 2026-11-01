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
"""

import json
import os
import sys
from datetime import date

import pandas as pd
import streamlit as st

# Asegurar que components/ esté en el path cuando se corre desde pages/
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from components import evolucion as ev
from components.api import fetch
from components.language import cargar_idiomas
from components.sidebar import render_sidebar
from components.ui import CSS_COMUN

st.set_page_config(
    page_title="Evolución — uy-social",
    page_icon="📈",
    layout="wide",
    initial_sidebar_state="expanded",
)

# Calcular puede tardar: la primera lectura de la base de cada run es en frío.
TIMEOUT_ANALISIS = 900
# Una ventana con menos mensajes que esto, o con menos de la mitad que la mediana
# de la serie, da tópicos poco comparables: se avisa en la vista previa.
MINIMO_DE_MENSAJES = 500

st.markdown(CSS_COMUN, unsafe_allow_html=True)
render_sidebar()

st.title("📈 Evolución de tópicos")
st.markdown(
    "Cómo cambian los temas de una **ventana de tiempo a la siguiente**: cuáles aparecen, cuáles crecen, "
    "cuáles se apagan, cuáles se dividen o se juntan. *Experimento.*"
)
with st.expander("📖 Cómo leer esta página"):
    st.markdown(
        "**En simple.** El modelo se corre por separado sobre cada **ventana** de tiempo (por ejemplo, 6 días) "
        "y cada vez sale una lista de tópicos nueva, sin relación con la anterior. Esta página los **empareja**: "
        "dos tópicos de ventanas seguidas son «el mismo tema» si hablan con palabras parecidas (y, si las "
        "ventanas se superponen, si comparten mensajes). Un tema seguido de ventana en ventana es un **hilo**.\n\n"
        "- **Nace**: un tema que no estaba en la ventana anterior. **Muere**: uno que no sigue en la siguiente.\n"
        "- **Se divide**: un tema pasa a ser dos o más. **Se fusiona**: varios se juntan en uno.\n"
        "- **Sin tópico**: los mensajes que el modelo no pudo ubicar en ningún tema. No se emparejan.\n"
        "- Si un tema falta una ventana y vuelve, sigue siendo el mismo hilo (se cambia con *Ventanas que un "
        "tema puede faltar*).\n\n"
        "**Ventanas superpuestas.** Con 6 días y 3 de superposición, cada ventana empieza 3 días después que la "
        "anterior y cada día cae en dos. Da continuidad (un tema que cruza el borde de una ventana queda entero "
        "en otra), pero también la infla: dos ventanas que comparten la mitad de los mensajes se parecen en "
        "parte por eso. Por eso los volúmenes cuentan cada mensaje **una sola vez**, y el análisis se compara "
        "con la **misma serie sin superposición** (tomando una ventana sí y una no).\n\n"
        "**Qué hay que mirar con cuidado.** Todas las ventanas tienen que correrse con la **misma configuración** "
        "del modelo: si cambia, cambia cuántos tópicos salen y los «nacimientos» y «muertes» son un efecto de "
        "eso. La página avisa cuando lo detecta."
    )
st.divider()

runs, err_runs = fetch("/runs")
if err_runs:
    st.error(f"No se pudo leer la lista de tareas: {err_runs}")
    st.stop()
series, err_series = fetch("/evolucion/series")
if err_series:
    st.warning(f"No se pudieron leer las series: {err_series}")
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


tab_analizar, tab_series, tab_nueva = st.tabs(["🔎 Analizar", "🗂️ Series", "➕ Nueva serie"])

# ══════════════════════════════════════════════════════════════════════════════
# SERIES (va antes que Analizar en el código: Analizar corta con `return`, y el
# botón «Analizar» de acá tiene que cargar los runs antes de que se dibuje el
# selector de allá).
# ══════════════════════════════════════════════════════════════════════════════
with tab_series:
    if not series:
        st.info("Todavía no hay series. Se crean en la pestaña **➕ Nueva serie**.", icon="🗂️")
    for serie in series:
        total = serie["ventanas_total"] or len(serie["tareas"])
        creadas = len(serie["tareas"])
        terminadas = serie["terminadas"]
        donde = "cluster" if serie["cluster"] else "local"
        with st.container(border=True):
            c1, c2, c3, c4 = st.columns([3, 1, 1, 1])
            c1.markdown(f"#### {serie['nombre']}")
            c1.caption(
                f"{serie['modelo'] or 'modelo ?'} · ventanas de {serie['largo']} días con {serie['superposicion']} "
                f"de superposición · {serie['config']['inicio']} a {serie['config']['fin']} · {donde}"
            )
            c2.metric("Terminadas", f"{terminadas} de {total}")
            c3.metric("Creadas", f"{creadas} de {total}")
            c4.metric("Con error", serie["estados"].get("ERROR", 0))
            st.progress(terminadas / total if total else 0.0)

            tabla = pd.DataFrame([
                {"Ventana": f"V{t['ventana']}", "Desde": t["desde"], "Hasta": t["hasta"], "Estado": t["status_r"],
                 "Tópicos": t["topic_qtty_r"], "Tarea": f"#{t['id_r']}"}
                for t in serie["tareas"]
            ])
            with st.expander("Tareas"):
                st.dataframe(tabla, use_container_width=True, hide_index=True)
                st.caption("El detalle de cada tarea (log, progreso, pasos del cluster) está en la página **Tareas**.")

            b1, b2 = st.columns(2)
            if b1.button("🔎 Analizar esta serie", key=f"evo_analizar_{serie['nombre']}",
                         disabled=terminadas < 2, use_container_width=True,
                         help="Carga sus ventanas terminadas en la pestaña Analizar." if terminadas >= 2
                         else "Hacen falta al menos dos ventanas terminadas."):
                _cargar_serie_en_analisis(serie["nombre"])
                st.success("Listo: sus ventanas terminadas quedaron elegidas en la pestaña **🔎 Analizar**.")
            if creadas < total:
                if b2.button(f"▶️ Crear las {total - creadas} ventanas que faltan", key=f"evo_resto_{serie['nombre']}",
                             use_container_width=True,
                             help="Misma configuración que la primera. Conviene esperar a que la primera termine bien."):
                    respuesta, err = fetch(
                        "/evolucion/series", method="POST",
                        payload=_payload_de_serie(serie["nombre"], serie["config"], serie["cluster"], False),
                    )
                    if err:
                        st.error(err)
                    else:
                        st.success(f"Se crearon {respuesta['creadas']} tareas.")
                        st.rerun()

# ══════════════════════════════════════════════════════════════════════════════
# NUEVA SERIE
# ══════════════════════════════════════════════════════════════════════════════
with tab_nueva:
    st.markdown(
        "Una serie es **un mismo modelo, con los mismos parámetros**, entrenado sobre cada ventana. Se crea una "
        "instancia y una tarea de entrenamiento por ventana (una instancia se entrena una sola vez)."
    )
    modelos = fetch("/models")[0] or []
    instancias = fetch("/model-instances")[0] or []
    snapshots = fetch("/snapshots")[0] or []
    pipelines = fetch("/preprocessing/pipelines")[0] or []
    idiomas_disponibles, _ = cargar_idiomas()

    nombre = st.text_input("Nombre de la serie", placeholder="ej. covid 2020 6-3", key="evo_nueva_nombre",
                           help="Identifica a la serie: las instancias se llaman serie-<nombre>-v01, v02…")

    st.markdown("**Período y ventanas**")
    c1, c2, c3, c4 = st.columns(4)
    inicio = c1.date_input("Desde", value=date(2020, 3, 2), key="evo_nueva_inicio")
    fin = c2.date_input("Hasta", value=date(2020, 3, 31), key="evo_nueva_fin")
    largo = c3.number_input("Largo de la ventana (días)", 1, 90, 6, key="evo_nueva_largo")
    superposicion = c4.number_input(
        "Superposición (días)", 0, 89, 3, key="evo_nueva_superposicion",
        help="Días que comparte cada ventana con la siguiente. La mitad del largo hace que cada día caiga en dos "
             "ventanas. 0 = ventanas contiguas.",
    )
    if superposicion >= largo:
        st.error("La superposición tiene que ser menor que el largo.")
    else:
        st.caption(f"Cada ventana empieza {largo - superposicion} día(s) después que la anterior.")

    st.markdown("**Corpus**")
    c1, c2 = st.columns(2)
    etiquetas_snap = {s["id_ss"]: f"{s['name_ss']} ({s['msg_qtty_ss']:,} mensajes)" for s in snapshots}
    id_ss = c1.selectbox(
        "Snapshot", [None, *etiquetas_snap], key="evo_nueva_id_ss",
        format_func=lambda i: "Corpus completo (sin snapshot)" if i is None else etiquetas_snap[i],
        help="Un snapshot fija el corte del corpus y hace la serie reproducible.",
    )
    idiomas = c2.multiselect("Idioma(s)", idiomas_disponibles, default=["es"] if "es" in idiomas_disponibles else [],
                             key="evo_nueva_idiomas", help="Vacío = todos.")

    st.markdown("**Modelo**")
    c1, c2 = st.columns(2)
    etiquetas_mdl = {m["id_mdl"]: m["name_mdl"] for m in modelos}
    id_mdl = c1.selectbox("Modelo", list(etiquetas_mdl), format_func=etiquetas_mdl.get, key="evo_nueva_id_mdl")
    de_este_modelo = {i["id_mi"]: i for i in instancias if i["id_mdl"] == id_mdl}
    copiar = c2.selectbox(
        "Copiar los parámetros de", [None, *de_este_modelo], key="evo_nueva_copiar",
        format_func=lambda i: "Los valores por defecto del modelo" if i is None else de_este_modelo[i]["name_mi"],
    )
    if copiar is not None:
        base = de_este_modelo[copiar]["params_mi"] or {}
    else:
        esquema = next((m["params_mdl"] for m in modelos if m["id_mdl"] == id_mdl), None) or {}
        base = {k: v["default"] for k, v in (esquema.get("properties") or {}).items() if "default" in v}
    # El texto se reinicia cuando cambia de dónde se copian los parámetros.
    origen = (id_mdl, copiar)
    if st.session_state.get("evo_nueva_origen") != origen:
        st.session_state["evo_nueva_origen"] = origen
        st.session_state["evo_nueva_params"] = json.dumps(base, ensure_ascii=False, indent=2)
    texto_params = st.text_area("Parámetros (JSON)", key="evo_nueva_params", height=220,
                                help="Los mismos para todas las ventanas. Se validan contra el esquema del modelo.")
    try:
        params_mi = json.loads(texto_params or "{}")
        if not isinstance(params_mi, dict):
            raise ValueError("tiene que ser un objeto")
    except ValueError as e:
        params_mi = None
        st.error(f"Los parámetros no son un JSON válido: {e}")

    st.markdown("**Preprocesamiento y ejecución**")
    c1, c2, c3 = st.columns(3)
    etiquetas_pp = {p["id_pp"]: p["name_pp"] for p in pipelines}
    id_pp = c1.selectbox("Pipeline", list(etiquetas_pp), format_func=etiquetas_pp.get, key="evo_nueva_id_pp")
    donde = c2.radio("Dónde corre", ["Local", "Cluster"], horizontal=True, key="evo_nueva_donde",
                     help="Local: el orquestador las toma de a una, en orden. Cluster: quedan esperando y cada "
                          "tarjeta de la página Tareas tiene los pasos.")
    solo_primera = c3.checkbox(
        "Crear solo la primera ventana", value=True, key="evo_nueva_solo_primera",
        help="Para probar el preprocesamiento y el modelo antes de encolar el resto. Las demás se crean después "
             "desde la pestaña Series.",
    )

    consulta = {
        "inicio": inicio.isoformat(), "fin": fin.isoformat(), "largo": int(largo),
        "superposicion": int(superposicion), "id_ss": id_ss, "idiomas": idiomas or None,
    }
    if st.button("👁️ Vista previa", disabled=superposicion >= largo):
        with st.spinner("Contando los mensajes de cada ventana…"):
            previa, err = fetch("/evolucion/series/vista-previa", method="POST", payload=consulta)
        if err:
            st.session_state.pop("evo_nueva_previa", None)
            st.error(err)
        else:
            st.session_state["evo_nueva_previa"] = (consulta, previa)

    guardada = st.session_state.get("evo_nueva_previa")
    if guardada:
        consulta_previa, previa = guardada
        if consulta_previa != consulta:
            st.warning("Cambiaron las fechas, las ventanas o el corpus desde la vista previa: volvé a pedirla.",
                       icon="🔄")
        else:
            tabla = pd.DataFrame(previa["ventanas"])
            mediana = float(tabla["mensajes"].median()) if len(tabla) else 0.0
            chicas = tabla[(tabla["mensajes"] < MINIMO_DE_MENSAJES) | (tabla["mensajes"] < mediana / 2)]
            st.markdown(
                f"**{len(tabla)} ventanas** de {largo} días, cada una {previa['paso']} día(s) después que la "
                f"anterior; la última termina el {previa['cubre_hasta']}."
            )
            if not chicas.empty:
                st.warning(
                    f"{len(chicas)} ventana(s) con pocos mensajes (menos de {MINIMO_DE_MENSAJES:,} o menos de la "
                    "mitad de la mediana): sus tópicos van a ser pocos y poco comparables.", icon="⚠️",
                )
            st.bar_chart(tabla.set_index("ventana")["mensajes"], height=200)
            st.dataframe(
                tabla.rename(columns={"ventana": "Ventana", "desde": "Desde", "hasta": "Hasta", "mensajes": "Mensajes"}),
                use_container_width=True, hide_index=True,
            )
            listo = bool(nombre.strip()) and params_mi is not None and id_mdl is not None and id_pp is not None
            if not nombre.strip():
                st.caption("Falta el nombre de la serie.")
            cuantas = 1 if solo_primera else len(tabla)
            if st.button(f"✅ Crear la serie ({cuantas} tarea{'s' if cuantas != 1 else ''})", type="primary",
                         disabled=not listo):
                payload = {
                    **consulta, "nombre": nombre.strip(), "id_mdl": id_mdl, "params_mi": params_mi,
                    "id_pp": id_pp, "cluster": donde == "Cluster", "solo_primera": solo_primera,
                }
                respuesta, err = fetch("/evolucion/series", method="POST", payload=payload)
                if err:
                    st.error(err)
                else:
                    ids = ", ".join(f"#{t['id_r']}" for t in respuesta["tareas"])
                    extra = (f" Cuando termine bien, las {respuesta['faltan']} restantes se crean desde la pestaña "
                             "**Series**." if respuesta["faltan"] else "")
                    st.success(f"Serie **{respuesta['nombre']}**: {respuesta['creadas']} tarea(s) creada(s) ({ids})."
                               + extra)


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
            "evolucionan los temas. Una serie se crea en la pestaña **➕ Nueva serie**.",
            icon="⏳",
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
            format_func=lambda n: "— elegir —" if n is None else n,
            help="Pone en la lista de abajo las ventanas terminadas de la serie.",
        )
    seleccion = st.multiselect(
        "Runs de la serie, en cualquier orden (se ordenan por fecha)",
        options=list(opciones),
        format_func=lambda i: _etiqueta_run(opciones[i]),
        key="evo_runs",
        help="Un run por ventana, con la misma configuración del modelo. Solo aparecen los runs de modelo terminados.",
    )

    with st.expander("⚙️ Parámetros del análisis"):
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
        filtrar_ruido = c6.checkbox(
            "Descartar tópicos que son casi puro stopword", value=True, key="evo_ruido",
            help="Un tópico como «de, que, la, el…» que aparece en todas las ventanas sería el hilo más largo sin "
                 "decir nada.",
        )

    if st.button("📈 Analizar", type="primary", disabled=len(seleccion) < 2):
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
            st.error(f"No se pudo analizar: {err}")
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
                   "analizar.", icon="🔄")

    st.divider()
    _resultado(reporte)


def _resultado(reporte: dict) -> None:
    for aviso in reporte["advertencias"]:
        st.warning(aviso, icon="⚠️")

    resumen = reporte["resumen"]
    eventos = resumen["eventos"]
    geo = reporte.get("geometria")
    if geo:
        st.caption(
            f"Ventanas de {geo['largo']} días, cada una {geo['paso']} día(s) después que la anterior"
            + (f" ({geo['superposicion']} de superposición)." if geo["superposicion"] else " (sin superposición).")
            + f" Emparejadas por {'palabras y mensajes' if reporte['config']['metodo'] == 'combinado' else 'palabras'}."
        )
    k1, k2, k3, k4, k5 = st.columns(5)
    k1.metric("Ventanas", resumen["ventanas"])
    k2.metric("Temas en total", f"{resumen['topicos']:,}", help="Sin contar «sin tópico» ni los tópicos de ruido.")
    k3.metric("Hilos persistentes", reporte["hilos_persistentes"],
              help="Temas que aparecen en 2 ventanas o más. El más largo dura "
                   f"{resumen['dias_maximo'] or '?'} días ({resumen['largo_maximo']} ventanas).")
    k4.metric("Mensajes en hilos persistentes", f"{resumen['proporcion_en_hilos_persistentes']:.0%}",
              help="De los mensajes que cayeron en algún tema, cada uno contado una vez.")
    k5.metric("Nacen / mueren", f"{resumen['tasa_nace']:.0%} / {resumen['tasa_muere']:.0%}",
              help=f"De los temas que podían nacer (desde la 2.ª ventana) y morir (hasta la anteúltima): "
                   f"{eventos['nace']} nacen y {eventos['muere']} mueren.")

    comparacion = ev.tabla_de_comparacion(reporte)
    if comparacion is not None:
        with st.container(border=True):
            st.markdown("**Con y sin superposición**")
            st.dataframe(comparacion, use_container_width=True, hide_index=True)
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
        with st.expander("🎯 ¿Las palabras encuentran lo mismo que los mensajes?"):
            st.dataframe(acuerdos, use_container_width=True, hide_index=True)
            st.caption(
                "En cada par de ventanas que se superponen, los mensajes en común dicen con exactitud qué tópico "
                "de una es cuál de la otra. Acá se mide si las palabras solas eligen ese mismo par: si aciertan "
                "casi siempre, emparejar por palabras es confiable también donde no hay mensajes en común."
            )

    hilos = reporte["hilos"]
    if not hilos:
        st.info("Con estos parámetros no hay ningún hilo persistente: ningún tema se repite entre ventanas. "
                "Probá con un parecido mínimo más bajo.", icon="🔍")

    tab_hilo, tab_fuente, tab_flujo, tab_eventos, tab_ventanas = st.tabs(
        ["🧵 Por hilo", "🌐 Por foro y red", "🔀 Flujo entre ventanas", "⚡ Eventos", "📊 Ventanas"]
    )

    with tab_hilo:
        if hilos:
            c1, c2, c3 = st.columns([3, 2, 2])
            orden = c1.radio("Orden", list(ev.ORDENES), format_func=ev.ORDENES.get, horizontal=True, key="evo_orden")
            cantidad = c2.slider("Hilos a mostrar", 5, max(5, len(hilos)), min(25, max(5, len(hilos))),
                                 key="evo_cantidad")
            valor = c3.radio("Color según", ["% de la ventana", "Mensajes"], horizontal=True, key="evo_valor",
                             help="El porcentaje compara ventanas de distinto tamaño; los mensajes, el volumen absoluto.")
            figura = ev.mapa_de_hilos(reporte, orden, cantidad, valor == "% de la ventana")
            st.plotly_chart(figura, use_container_width=True)
            st.caption("Cada fila es un hilo (un tema seguido en el tiempo) y cada columna una ventana. "
                       "Pasá el mouse para ver los mensajes y las palabras de esa ventana.")

            st.subheader("Un hilo en detalle")
            por_id = {h["id"]: h for h in hilos}
            elegido = st.selectbox(
                "Hilo", list(por_id), key="evo_hilo",
                format_func=lambda i: f"#{i} · {por_id[i]['etiqueta']} · {por_id[i].get('dias') or '?'} días · "
                                      f"{ev.volumen(por_id[i]):,} mensajes",
            )
            hilo = por_id[elegido]
            d1, d2, d3, d4, d5 = st.columns(5)
            d1.metric("Ventanas con el tema", hilo["largo"])
            d2.metric("Días que cubre", hilo.get("dias") or "?")
            d3.metric("Primera / última", f"V{hilo['primera'] + 1} / V{hilo['ultima'] + 1}")
            d4.metric("Ventanas que falta", hilo["huecos"])
            d5.metric("Mensajes", f"{ev.volumen(hilo):,}", help="Distintos: cada mensaje contado una vez, aunque "
                                                                  "caiga en dos ventanas.")
            st.plotly_chart(ev.figura_de_hilo(reporte, hilo), use_container_width=True)
            st.dataframe(ev.tabla_de_hilo(reporte, hilo), use_container_width=True, hide_index=True)

    with tab_fuente:
        if not hilos:
            st.info("Sin hilos no hay nada que repartir.", icon="🔍")
        else:
            modo = st.radio(
                "Mirar", ["Un hilo, repartido por foro o red", "Un foro o red, repartido por hilo"],
                horizontal=True, key="evo_modo",
            )
            nivel_nombre = st.radio("Nivel", ["Foro", "Red social"], horizontal=True, key="evo_nivel")
            nivel = "foros" if nivel_nombre == "Foro" else "redes"
            if modo.startswith("Un hilo"):
                por_id = {h["id"]: h for h in hilos}
                elegido = st.selectbox(
                    "Hilo", list(por_id), key="evo_hilo_fuente",
                    format_func=lambda i: f"#{i} · {por_id[i]['etiqueta']} · {ev.volumen(por_id[i]):,} mensajes",
                )
                figura = ev.hilo_por_fuente(reporte, por_id[elegido], nivel)
                if figura is None:
                    st.info("Este hilo no tiene desglose por fuente.", icon="🔍")
                else:
                    st.plotly_chart(figura, use_container_width=True)
                    st.caption("De dónde vienen los mensajes del tema en cada ventana. Si la composición cambia, "
                               "el tema se mudó de un foro a otro.")
            else:
                disponibles = ev.fuentes_disponibles(reporte, nivel)
                c1, c2 = st.columns([3, 1])
                clave = c1.selectbox(
                    "Foro" if nivel == "foros" else "Red social", disponibles, key=f"evo_fuente_{nivel}",
                    format_func=lambda k: f"{k} · {sum(reporte['totales'][nivel][k]):,} mensajes por ventana, sumados",
                )
                porcentaje = c2.checkbox("En %", value=True, key="evo_pct_fuente",
                                         help="Qué parte de los mensajes del foro cae en cada hilo, en cada ventana.")
                figura = ev.fuente_por_hilo(reporte, clave, nivel, en_porcentaje=porcentaje)
                if figura is None:
                    st.info("Esta fuente no tiene mensajes en la serie.", icon="🔍")
                else:
                    st.plotly_chart(figura, use_container_width=True)
                    st.caption("Qué temas dominan en este foro y cómo cambian de ventana en ventana (los 8 hilos con "
                               "más mensajes ahí). «Resto» agrupa lo demás: otros hilos, temas de una sola ventana, "
                               "«sin tópico» y ruido.")

    with tab_flujo:
        por_ventana = st.slider("Tópicos por ventana", 3, 25, 8, key="evo_flujo_n",
                                help="Los más grandes de cada ventana. Con más, el diagrama se vuelve ilegible.")
        figura = ev.flujo(reporte, por_ventana)
        if figura is None:
            st.info("Con estos parámetros ningún tópico grande se vincula con otro de otra ventana.", icon="🔍")
        else:
            st.plotly_chart(figura, use_container_width=True)
            st.caption("Cada columna es una ventana. Una línea une dos tópicos que son el mismo tema, y su ancho es "
                       "el tamaño del más chico de los dos. Un tema que se divide tiene varias líneas hacia la "
                       "derecha; uno que se fusiona, varias hacia la izquierda.")

    with tab_eventos:
        minimo = st.slider("Tamaño mínimo del tema (mensajes)", 0, 500, 30, 10, key="evo_min",
                           help="Los temas muy chicos nacen y mueren todo el tiempo y tapan lo importante.")
        st.plotly_chart(ev.nacimientos_y_muertes(reporte, minimo), use_container_width=True)
        c1, c2 = st.columns([2, 2])
        tipo = c1.selectbox("Qué listar", list(ev.TIPOS_DE_EVENTO), format_func=ev.TIPOS_DE_EVENTO.get,
                            key="evo_tipo")
        etiquetas = ev.etiquetas_de_ventanas(reporte)
        ventana = c2.selectbox("Ventana", [None, *range(len(etiquetas))], key="evo_ventana_evento",
                               format_func=lambda i: "Todas" if i is None else etiquetas[i])
        tabla = ev.tabla_de_eventos(reporte, tipo, ventana, minimo)
        st.caption(f"{len(tabla)} tema(s) con al menos {minimo} mensajes. «Nace» no se puede saber en la primera "
                   "ventana, ni «muere» en la última.")
        st.dataframe(tabla, use_container_width=True, hide_index=True)

    with tab_ventanas:
        st.plotly_chart(ev.composicion_de_ventanas(reporte), use_container_width=True)
        st.caption("Qué hay en cada ventana. Si «Sin tópico» crece, aparece algo que el modelo no sabe ubicar: "
                   "a veces es un tema nuevo todavía sin masa suficiente.")
        st.dataframe(ev.tabla_de_ventanas(reporte), use_container_width=True, hide_index=True)


with tab_analizar:
    _analizar()
