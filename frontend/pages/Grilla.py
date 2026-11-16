"""
Página: Grid search. Crea de una vez una instancia por cada combinación de
hiperparámetros y una tarea de entrenamiento por cada instancia, todas sobre el
mismo corpus, pipeline y fuentes. Corren en el orquestador local o en el
cluster; para el cluster, da los pasos para correrlas juntas.

No agrega nada al backend: usa `POST /model-instances` y `POST /runs`, y reconoce
las tareas de una grilla por `params_r["grilla"]` (ver `components/grilla.py`).
Cada tarea sigue teniendo su tarjeta en Tareas, por si hay que correr una suelta.
"""

import io
import os
import sys
import tarfile
import time

from urllib.parse import urlencode

import streamlit as st

# Asegurar que components/ esté en el path cuando se corre desde pages/
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from components import grilla
from components.api import API_PUBLICA, fetch, fetch_binario, subir_archivo
from components.colores import color_tema
from components.cluster import (
    ESTADO_EN_CLUSTER,
    _render_paso,
    carpeta_local,
    espera_en_cluster,
    usuario_cluster,
)
from components.comparison import PRESELECT, preselection
from components.language import (
    RANGO_PROB_COMPLETO,
    aviso_filtro_incompatible,
    cargar_idiomas,
    params_de_probabilidad,
)
from components.sidebar import render_sidebar
from components.sources import cargar_redes, fuentes_de_params, selector_fuentes, texto_fuentes
from components.ui import ESTADO_LEGIBLE, metric_row, numero

st.set_page_config(
    page_title="Grid search · ReTópico",
    page_icon="static/retopico_icono.svg",
    layout="wide",
    initial_sidebar_state="expanded",
)

IMPORTAR_TAR = "El TAR completo"
IMPORTAR_ZIPS = "Zips sueltos"


def campo_valores(id_mdl: int, clave: str, prop: dict) -> tuple[list, str | None]:
    """El campo de un hiperparámetro. Devuelve `(valores, error)`.

    La key lleva el modelo: al cambiar de modelo base no se arrastran valores de
    otro que tenga un hiperparámetro con el mismo nombre.
    """
    key = f"gr_p_{id_mdl}_{clave}"
    etiqueta = f"{prop.get('title', clave)} · `{clave}`"
    ayuda = prop.get("description") or None
    tipo, _ = grilla.tipo_de(prop)

    if "enum" in prop or tipo == "boolean":
        if "enum" in prop:
            opciones = list(prop["enum"])
            if not opciones:
                return [], "El enum no tiene opciones válidas en el schema."
            inicial = prop.get("default") if prop.get("default") in opciones else opciones[0]
            formato = str
        else:
            opciones = [True, False]
            inicial = bool(prop.get("default", False))
            formato = lambda v: "sí" if v else "no"
        st.session_state.setdefault(key, [inicial])
        valores = st.multiselect(etiqueta, opciones, format_func=formato, key=key, help=ayuda)
        error = None if valores else "Elegí al menos uno."
    else:
        st.session_state.setdefault(key, grilla.texto_inicial(prop))
        kwargs = {"key": key, "help": ayuda}
        if tipo == "string":
            kwargs["placeholder"] = 'ej. "valor 1", "valor 2"'
            nota_comillas = 'Cada texto entre comillas (" o \'). Usá null sin comillas para automático.'
            kwargs["help"] = f"{ayuda} · {nota_comillas}" if ayuda else nota_comillas
        texto = st.text_input(etiqueta, **kwargs)
        valores, error = grilla.parsear_valores(texto, prop)

    if error:
        st.caption(f":red[{error}]")
    elif len(valores) > 1:
        st.caption(f"{len(valores)} valores")
    return valores, error


def preparar_archivos(ids: list[int]) -> dict:
    """Revisa que el corpus de la grilla esté preprocesado y junta los YAML de sus
    tareas en un .tar (el login del cluster no tiene `unzip`, pero sí `tar`). La
    cobertura se pide una vez: todas comparten corpus y pipeline."""
    with st.spinner("Revisando el preprocesamiento…", show_time=True):
        cobertura, err = fetch(f"/runs/{ids[0]}/cobertura", timeout=120)
    if err:
        return {"estado": "error", "detalle": err}
    if not cobertura["completo"]:
        return {"estado": "incompleto", **cobertura}

    buffer = io.BytesIO()
    barra = st.progress(0.0)
    ahora = time.time()
    with tarfile.open(fileobj=buffer, mode="w") as tf:
        for n, id_r in enumerate(ids, 1):
            barra.progress(n / len(ids), text=f"Configuración de la tarea #{id_r}...")
            contenido, err = fetch_binario(f"/runs/{id_r}/exportar/yaml")
            if err:
                barra.empty()
                return {"estado": "error", "detalle": f"Tarea #{id_r}: {err}"}
            info = tarfile.TarInfo(f"run_{id_r}_config.yaml")
            info.size = len(contenido)
            info.mtime = ahora
            info.mode = 0o644
            tf.addfile(info, io.BytesIO(contenido))
    barra.empty()
    return {"estado": "ok", "ids": ids, "tar": buffer.getvalue(), "total": cobertura["total"]}


def importar_resultados(archivos: list[tuple[str, bytes]], pendientes: list[int]) -> list[tuple[str, str]]:
    """Importa cada `run_<id>_modelo.zip` en su tarea, por el ID del nombre.
    Devuelve un `(tipo, texto)` por archivo, para mostrar después del rerun."""
    resultados = []
    barra = st.progress(0.0)
    for n, (nombre, contenido) in enumerate(archivos, 1):
        barra.progress(n / len(archivos), text=f"Importando {nombre}...")
        id_r = grilla.id_de_resultado(nombre)
        if id_r is None:
            resultados.append(("error", f"`{nombre}`: el nombre no es `run_<id>_modelo.zip`."))
        elif id_r not in pendientes:
            resultados.append(("error", f"`{nombre}`: la tarea #{id_r} no espera un resultado en esta grilla."))
        else:
            resultado, err = subir_archivo(f"/runs/{id_r}/importar/modelo", "archivo", nombre, contenido)
            resultados.append(
                ("error", f"Tarea #{id_r}: {err}") if err
                else ("success", f"Tarea #{id_r}: {resultado['mensaje']}")
            )
    barra.empty()
    return resultados


def borrar_grilla(tareas: list[dict]) -> tuple[int, list[str]]:
    """Borra las tareas y, de cada una que se pudo borrar, su instancia. Devuelve
    cuántas tareas borró y lo que no se pudo. Qué se puede borrar lo decide la API:
    una tarea con resultados o una instancia que usa otra tarea se quedan."""
    borradas, fallos = 0, []
    barra = st.progress(0.0)
    for n, run in enumerate(tareas, 1):
        barra.progress(n / len(tareas), text=f"Tarea #{run['id_r']}...")
        _, err = fetch(f"/runs/{run['id_r']}", method="DELETE")
        if err:
            fallos.append(f"Tarea #{run['id_r']}: {err}")
            continue
        borradas += 1
        if run.get("id_mi") is not None:
            _, err = fetch(f"/model-instances/{run['id_mi']}", method="DELETE")
            if err:
                fallos.append(f"Instancia {run['id_mi']} (de la tarea #{run['id_r']}): {err}")
    return borradas, fallos


render_sidebar()

st.title("Grid search")
st.caption(
    "Varias combinaciones de hiperparámetros de un modelo de una sola vez: una instancia "
    "y una tarea de entrenamiento por combinación, todas sobre el mismo corpus, pipeline "
    "y fuentes, en tu PC o en el cluster."
)

runs, err_runs = fetch("/runs")
grillas = grilla.agrupar(runs or [])

# Lo que dejó la creación antes del rerun. Se aplica acá, antes de dibujar los
# widgets: Streamlit no deja tocar la key de uno que ya se dibujó.
creada = st.session_state.pop("gr_creada", None)
if creada and creada["tareas"]:
    # Asignar y no pop(): con pop() el navegador conserva el texto y lo vuelve
    # a mandar en el rerun siguiente, y el nombre recién usado aparece repetido.
    st.session_state["gr_nombre"] = ""
    st.session_state["gr_sel"] = creada["nombre"]

# ══════════════════════════════════════════════════════════════════════════════
# TAB 1 — NUEVA GRILLA
# ══════════════════════════════════════════════════════════════════════════════
def render_nueva() -> None:
    if creada:
        if creada["tareas"]:
            if creada.get("for_cluster", True):
                st.success(
                    f"Grilla **{creada['nombre']}**: {len(creada['tareas'])} instancia(s) y tarea(s) "
                    f"creadas (#{creada['tareas'][0]} a #{creada['tareas'][-1]}). Los pasos para "
                    "correrlas están en la pestaña 'Ver grillas'.",
                    icon=":material/check_circle:",
                )
            else:
                st.success(
                    f"Grilla **{creada['nombre']}**: {len(creada['tareas'])} instancia(s) y tarea(s) "
                    f"encoladas (#{creada['tareas'][0]} a #{creada['tareas'][-1]}). El orquestador local "
                    "las irá ejecutando una a una; su progreso está en la página **Tareas**.",
                    icon=":material/check_circle:",
                )
        if creada["fallo"]:
            st.error(creada["fallo"])

    modelos_raw, err_mdl = fetch("/models")
    snapshots, err_snap = fetch("/snapshots")
    pipelines, err_pp = fetch("/preprocessing/pipelines")
    idiomas_disponibles, IDIOMA_SIN_DETECTAR = cargar_idiomas()
    redes = cargar_redes()

    # Lo que impide crear. Se junta y se muestra al final, al lado del botón.
    problemas = []
    if err_runs:
        problemas.append(f"No se pudieron leer las tareas existentes: {err_runs}")
    if err_snap:
        st.error(f"No se pudieron cargar los snapshots: {err_snap}")
        problemas.append(f"Error al cargar snapshots: {err_snap}")
    if err_pp:
        st.error(f"No se pudieron cargar los pipelines de preprocesamiento: {err_pp}")
        problemas.append(f"Error al cargar pipelines: {err_pp}")
    if err_mdl:
        st.error(f"No se pudieron cargar los modelos: {err_mdl}")
        return

    modelos = [m for m in (modelos_raw or []) if m.get("trainable_mdl")]
    if not modelos:
        st.info("No hay modelos entrenables cargados.", icon=":material/info:")
        return

    snapshots = snapshots or []
    pipelines = pipelines or []

    etiquetas_mdl = {m["id_mdl"]: m["name_mdl"] for m in modelos}
    etiquetas_pp = {p["id_pp"]: p["name_pp"] for p in pipelines}
    etiquetas_snap = {
        s["id_ss"]: f"{s['name_ss']} ({numero(s['msg_qtty_ss'])} mensajes)" for s in snapshots
    }

    # Bloques numerados con los colores de "Encolar tarea" (Tareas): modelo
    # violeta, datos celeste, preprocesamiento ámbar.
    # ── 1 · Modelo ──
    bloque = st.container(border=True)
    bloque.markdown(":violet-badge[:material/model_training: 1 · Modelo] **Qué se entrena**")
    col_mdl, col_nombre = bloque.columns(2)
    id_mdl = col_mdl.selectbox(
        "Modelo base",
        options=list(etiquetas_mdl),
        format_func=lambda i: etiquetas_mdl.get(i, str(i)),
        key="gr_id_mdl",
    )
    nombre = col_nombre.text_input(
        "Nombre de la grilla",
        placeholder="ej. bertopic-oct",
        help=(
            "Va adelante en el nombre de cada instancia y de cada tarea, seguido de los "
            "hiperparámetros que cambian. Corto: el nombre de una instancia tiene "
            f"{grilla.MAX_NOMBRE} caracteres."
        ),
        key="gr_nombre",
    ).strip()
    if nombre in grillas:
        problemas.append(f"Ya hay una grilla que se llama **{nombre}**: usá otro nombre.")

    # ── 2 · Hiperparámetros ──
    bloque = st.container(border=True)
    bloque.markdown(":violet-badge[:material/tune: 2 · Hiperparámetros] **Qué valores se combinan**")
    bloque.caption(
        "Varios valores separados por coma (`10, 20, 30` o `\"es\", \"en\"`) se combinan entre sí; "
        "con uno solo, el hiperparámetro queda fijo. El decimal va con punto (`0.5`) y los "
        "textos, entre comillas (`\"` o `'`). "
        "`null` es automático, donde se acepta."
    )
    modelo = next(m for m in modelos if m["id_mdl"] == id_mdl)
    props = (modelo.get("params_mdl") or {}).get("properties", {})
    valores = {}
    columnas = bloque.columns(2)
    for n, (clave, prop) in enumerate(props.items()):
        with columnas[n % 2]:
            valores[clave], error = campo_valores(id_mdl, clave, prop)
        if error:
            problemas.append(f"`{clave}`: {error}")

    # Mismos selectores que "Encolar tarea" en Tareas, con sus propias keys.
    st.session_state.setdefault("gr_fecha_inicio", None)
    st.session_state.setdefault("gr_fecha_fin", None)
    st.session_state.setdefault("gr_idiomas", [])
    st.session_state.setdefault("gr_prob", RANGO_PROB_COMPLETO)

    # ── 3 · Datos ──
    datos = st.container(border=True)
    datos.markdown(":blue-badge[:material/database: 3 · Datos] **Qué mensajes entran**")
    col_a, col_b = datos.columns(2)
    with col_a:
        id_ss = st.selectbox(
            "Corpus",
            options=[None] + list(etiquetas_snap),
            format_func=lambda i: (
                "Corpus completo (sin snapshot)" if i is None else etiquetas_snap.get(i, str(i))
            ),
            help="Un snapshot fija el corte del corpus para que la grilla sea reproducible.",
            key="gr_id_ss",
        )
        if id_ss is None:
            st.caption(
                ":orange[:material/warning:] Sin snapshot, si el recolector trae mensajes nuevos "
                "las tareas de la grilla dejan de comparar sobre el mismo corpus."
            )
    with col_b:
        fecha_inicio, fecha_fin = st.columns(2)
        f_inicio = fecha_inicio.date_input("Desde", key="gr_fecha_inicio")
        f_fin = fecha_fin.date_input("Hasta", key="gr_fecha_fin")

    col_language, col_prob = datos.columns(2)
    with col_language:
        selected_languages = st.multiselect(
            "Idioma(s)",
            idiomas_disponibles + [IDIOMA_SIN_DETECTAR],
            format_func=lambda i: "sin detectar" if i == IDIOMA_SIN_DETECTAR else i,
            help="Vacío = todos.",
            placeholder="Todos",
            key="gr_idiomas",
        )
    with col_prob:
        prob_range = st.slider(
            "Confianza de la detección",
            min_value=0.0,
            max_value=1.0,
            step=0.05,
            help="Todo el rango = sin filtrar.",
            key="gr_prob",
        )
    with datos:
        aviso_filtro_incompatible(selected_languages, IDIOMA_SIN_DETECTAR, prob_range)
        # Las fuentes son scope igual que el idioma. None = no se descartó nada.
        included_forums = selector_fuentes(redes, "gr")
    no_sources = included_forums is not None and not included_forums

    language_filters = params_de_probabilidad(prob_range)
    if selected_languages:
        language_filters["idiomas"] = list(selected_languages)

    params_r = {grilla.CLAVE_GRILLA: nombre, **language_filters}
    if f_inicio:
        params_r["fecha_inicio"] = f_inicio.isoformat()
    if f_fin:
        params_r["fecha_fin"] = f_fin.isoformat()
    if included_forums is not None:
        params_r["foros"] = included_forums

    if f_inicio and f_fin and f_inicio > f_fin:
        problemas.append("'Desde' no puede ser posterior a 'Hasta'.")
    elif no_sources:
        problemas.append("Incluí al menos un foro: sin fuentes las tareas no tendrían mensajes.")
    else:
        consulta = urlencode(
            {k: v for k, v in params_r.items() if k != grilla.CLAVE_GRILLA}
            | ({"id_ss": id_ss} if id_ss else {}),
            doseq=True,
        )
        # Cada tecla en un hiperparámetro reejecuta la página: el conteo se pide
        # de nuevo solo cuando cambia el corpus.
        if st.session_state.get("gr_conteo", (None, None))[0] != consulta:
            conteo, err = fetch(f"/mensajes/conteo?{consulta}")
            if err:
                datos.warning(f"No se pudo calcular el conteo: {err}")
            else:
                st.session_state["gr_conteo"] = (consulta, conteo["cantidad"])
        if st.session_state.get("gr_conteo", (None, None))[0] == consulta:
            cantidad = st.session_state["gr_conteo"][1]
            # El número en la key: cuando un filtro lo cambia, la badge es nueva y
            # entra con un salto (ver MOVIMIENTO_CSS).
            datos.container(key=f"conteo_v{cantidad}").markdown(
                f":blue-badge[:material/forum: {numero(cantidad)} mensajes] :gray[en ese corpus]")

    # ── 4 · Preprocesamiento ──
    bloque = st.container(border=True)
    bloque.markdown(":orange-badge[:material/cleaning_services: 4 · Preprocesamiento] "
                    "**Cómo se limpia el texto**")
    id_pp = bloque.selectbox(
        "Pipeline de preprocesamiento",
        options=list(etiquetas_pp),
        format_func=lambda i: etiquetas_pp.get(i, str(i)),
        help=(
            "El corpus tiene que estar ya preprocesado con este pipeline para correr la "
            "grilla en lote: se revisa al preparar los archivos."
        ),
        key="gr_id_pp",
    )
    if id_pp is None:
        problemas.append("No hay ningún pipeline de preprocesamiento cargado.")

    # ── 5 · Combinaciones ──
    total = grilla.cantidad(valores)
    claves = grilla.barridos(valores)
    combinaciones, nombres = [], []
    if total > grilla.MAX_COMBINACIONES:
        problemas.append(
            f"Son {numero(total)} combinaciones y el máximo es {grilla.MAX_COMBINACIONES}: cada una "
            "es un job en el cluster. Sacá valores."
        )
    elif total > 0:
        combinaciones = grilla.expandir(valores)
        nombres, error = grilla.nombrar(nombre or "…", combinaciones, claves)
        if error:
            problemas.append(error)

    bloque = st.container(border=True)
    # Cuántas salen, como en el conteo de mensajes: entra con un salto al cambiar.
    bloque.container(key=f"conteo_v_comb{total}").markdown(
        f":green-badge[:material/grid_view: 5 · Combinaciones] **{numero(total)}** "
        f":gray[instancia(s) y tarea(s)]")
    if nombres:
        bloque.dataframe(
            [
                {"Instancia y tarea": n, **{c: grilla.formatear(combo[c]) for c in claves}}
                for n, combo in zip(nombres, combinaciones)
            ],
            width="stretch",
            hide_index=True,
        )
        if not claves:
            bloque.caption("Ningún hiperparámetro tiene más de un valor: es una sola instancia.")

    for problema in problemas:
        st.caption(f":red[• {problema}]")
    # Aparte de los problemas: un formulario sin nombre no es un error.
    if not nombre:
        st.caption("Poné un nombre a la grilla para poder crearla.")

    for_cluster = st.toggle(
        "Ejecutar en el cluster",
        value=True,
        key="gr_for_cluster",
        help=(
            "Marcado: las tareas esperan el resultado del cluster Slurm. "
            "Desmarcado: las toma y ejecuta el orquestador local en esta PC."
        ),
    )

    if for_cluster:
        texto_boton = f"Crear {total} instancia(s) y mandarlas al cluster" if nombres else "Crear la grilla"
    else:
        texto_boton = f"Crear {total} instancia(s) y encolarlas en la PC" if nombres else "Crear la grilla"

    if st.button(
        texto_boton, icon=":material/rocket_launch:",
        type="primary", disabled=bool(problemas) or not nombre, width="stretch",
        key="gr_crear",
    ):
        tareas, fallo = [], None
        barra = st.progress(0.0)
        for n, (nombre_combo, params_mi) in enumerate(zip(nombres, combinaciones), 1):
            barra.progress(n / total, text=f"{n} de {total}: {nombre_combo}")
            instancia, err = fetch("/model-instances", method="POST", payload={
                "id_mdl": id_mdl, "name_mi": nombre_combo, "params_mi": params_mi,
            })
            if err:
                fallo = f"No se pudo crear la instancia **{nombre_combo}**: {err}"
                break
            tarea, err = fetch("/runs", method="POST", payload={
                "id_pp": int(id_pp),
                "id_ss": int(id_ss) if id_ss else None,
                "id_mi": instancia["id_mi"],
                "desc_r": nombre_combo,
                "params_r": params_r,
                "is_training_r": True,
                "for_cluster": for_cluster,
            })
            if err:
                fallo = (
                    f"La instancia **{nombre_combo}** (id {instancia['id_mi']}) se creó pero "
                    f"su tarea no: {err} Encolala desde Tareas o borrala desde Modelos."
                )
                break
            tareas.append(tarea["id_r"])
        if fallo and n < total:
            fallo += f" Quedaron sin crear {total - n} combinación(es) más."
        st.session_state["gr_creada"] = {
            "nombre": nombre, "tareas": tareas, "fallo": fallo, "for_cluster": for_cluster,
        }
        st.rerun()

# ══════════════════════════════════════════════════════════════════════════════
# TAB 2 — VER GRILLAS
# ══════════════════════════════════════════════════════════════════════════════
def render_grillas() -> None:
    if err_runs:
        st.error(err_runs)
        return
    # Antes del corte de abajo: borrar la única grilla deja la lista vacía.
    borrada = st.session_state.pop("gr_borrada", None)
    if borrada:
        nombre_borrada, cantidad, fallos = borrada
        if cantidad:
            st.success(f"Grilla **{nombre_borrada}**: se borraron {cantidad} tarea(s) con sus instancias.",
                       icon=":material/delete:")
        for fallo in fallos:
            st.error(fallo)
    if not grillas:
        st.info("Todavía no hay grillas. Creá una en la pestaña 'Nueva grilla'.", icon=":material/inbox:")
        return

    # Una grilla cuyas tareas se borraron ya no está entre las opciones.
    if st.session_state.get("gr_sel") not in grillas:
        st.session_state.pop("gr_sel", None)
    col_sel, col_recargar = st.columns([8, 1], vertical_alignment="bottom")
    elegida = col_sel.selectbox(
        "Grilla",
        options=list(grillas),
        format_func=lambda g: f"{g} · {len(grillas[g])} tarea(s)",
        key="gr_sel",
    )
    # Solo el ícono: con texto, en una ventana angosta se parte en varias líneas.
    col_recargar.button("", icon=":material/refresh:", key="gr_recargar", help="Recargar", width="stretch")

    tareas = sorted(grillas[elegida], key=lambda r: r["id_r"])
    pendientes = [r["id_r"] for r in tareas if espera_en_cluster(r)]
    terminadas = sum(1 for r in tareas if r["status_r"] == "FINISHED")

    cards = [
        ("blue", "grid_view", "Tareas", len(tareas)),
        ("violet", "dns", "Esperando el resultado", len(pendientes)),
        ("green", "check_circle", "Terminadas", terminadas),
    ]
    # La grilla y el valor en la key: al cambiar de grilla, las tarjetas vuelven a entrar.
    metric_row(cards, f"tarjeta_grilla_{elegida}_", with_value=True)
    # Cuánto le falta a la grilla, de un vistazo.
    st.progress(terminadas / len(tareas), text=f"{terminadas} de {len(tareas)} terminadas")
    # Todas comparten el scope: alcanza con el de la primera.
    st.caption(f"**Fuentes:** {texto_fuentes(fuentes_de_params(tareas[0].get('params_r'), cargar_redes()))}")

    # `topic_qtty_r` no lo escribe nadie: la cantidad sale de `topic_diversity`, que el
    # orquestador corre al terminar cada tarea (mismo criterio que el Dashboard). Una
    # importada del cluster la tiene cuando se evalúa.
    evaluaciones, _ = fetch("/evaluations")
    topicos = {
        ev["id_r"]: ev["global"].get("topics")
        for ev in evaluaciones or []
        if ev["name_em"] == "topic_diversity" and ev["status_ev"] == "FINISHED" and ev.get("global")
    }

    # El estado como píldora de color, con los mismos textos y colores que las
    # badges de Tareas. Los tópicos, como barra contra el máximo de la grilla:
    # se ve qué combinaciones dieron muchos o pocos.
    max_topicos = max((topicos.get(r["id_r"]) or r.get("topic_qtty_r") or 0 for r in tareas), default=0)
    legibles = list(ESTADO_LEGIBLE.values())
    st.dataframe(
        [
            {
                "Tarea": f"#{r['id_r']}",
                "Instancia": r.get("instancia") or "—",
                "Modelo": r.get("modelo") or "—",
                "Estado": [ESTADO_LEGIBLE.get(
                    ESTADO_EN_CLUSTER if espera_en_cluster(r) else r["status_r"],
                    (r["status_r"].lower(), "gray"))[0]],
                "Tópicos": topicos.get(r["id_r"]) or r.get("topic_qtty_r"),
            }
            for r in tareas
        ],
        column_config={
            "Estado": st.column_config.MultiselectColumn(
                options=[texto for texto, _ in legibles],
                color=[color_tema()[color] for _, color in legibles]),
            "Tópicos": st.column_config.ProgressColumn(
                format="%d", min_value=0, max_value=max(max_topicos, 1), color="blue",
                help="Relativo a la tarea de la grilla que dio más tópicos."),
        },
        width="stretch",
        hide_index=True,
    )

    # Métricas y gráficos de las tareas, una al lado de la otra: en Comparar runs.
    if st.button("Comparar esta grilla", icon=":material/compare_arrows:", key="gr_comparar", disabled=not terminadas,
                 help="Abre Comparar runs con las tareas terminadas de la grilla."):
        st.session_state[PRESELECT] = preselection(grids=[elegida])
        st.switch_page("pages/Comparar.py")

    # Las que la API deja borrar: sin resultado. Una FINISHED tiene tópicos.
    borrables = [r for r in tareas if r["status_r"] in ("INTERRUPTED", "ERROR")]
    with st.popover("Borrar la grilla", icon=":material/delete:", disabled=not borrables,
                    help="Pide confirmación."):
        st.error(
            f"Se borran las {len(borrables)} tarea(s) de **{elegida}** que no tienen resultado, "
            "con sus instancias. No se puede deshacer."
            + (
                f" Las demás ({len(tareas) - len(borrables)}) se quedan."
                if len(borrables) < len(tareas) else ""
            ),
            icon=":material/warning:",
        )
        st.caption("Lo que ya esté subido o corriendo en el cluster no se toca.")
        if st.button("Sí, borrar", type="primary", key="gr_borrar"):
            borradas, fallos = borrar_grilla(borrables)
            st.session_state.pop(f"gr_lote_{elegida}", None)
            st.session_state["gr_borrada"] = (elegida, borradas, fallos)
            st.rerun()

    # Antes del corte de abajo: si se importó todo, ya no queda nada pendiente.
    de_grilla, resultados = st.session_state.get("gr_importados", (None, []))
    if de_grilla == elegida:
        for tipo, texto in resultados:
            (st.error if tipo == "error" else st.success)(texto)

    if not pendientes:
        es_grilla_local = not any((r.get("params_r") or {}).get("cluster") for r in tareas)
        if es_grilla_local:
            activas = sum(1 for r in tareas if r["status_r"] in ("CREATED", "READY", "RUNNING"))
            if activas:
                st.info(
                    f"Esta grilla se configuró para ejecutarse localmente en tu PC. Hay **{activas}** "
                    "tarea(s) en ejecución o esperando al orquestador local. Su progreso y sus logs "
                    "están en la página **Tareas**.",
                    icon=":material/computer:",
                )
            elif terminadas == len(tareas):
                st.success("Todas las tareas locales de esta grilla finalizaron.",
                           icon=":material/check_circle:")
            else:
                st.warning(
                    f"Terminaron {terminadas} de {len(tareas)} tarea(s). Las demás quedaron en "
                    "ERROR o se cortaron: su log está en **Tareas**, desde donde se "
                    "reintentan. Las que no tienen resultado se pueden borrar con «Borrar la grilla».",
                    icon=":material/warning:",
                )
        else:
            st.success("Ninguna tarea de esta grilla espera un resultado del cluster.",
                       icon=":material/check_circle:")
        return

    st.subheader(":violet[:material/dns:] Correr la grilla en el cluster")
    st.caption(
        f"Para las {len(pendientes)} tarea(s) que esperan el resultado. Cada una tiene además "
        "sus pasos propios en la página Tareas."
    )

    usuario = usuario_cluster()
    if not usuario:
        st.warning(
            "Falta tu usuario del cluster: los comandos van con `<tu_usuario>`. Para que "
            "salgan completos, agregá `CLUSTER_USUARIO` a tu `.env` y recreá el frontend "
            "con `docker compose up -d frontend` (ver `.env.example`).",
            icon=":material/person_off:",
        )

    st.markdown("**1. Bajá los archivos**")
    clave_lote = f"gr_lote_{elegida}"
    if st.button(
        "Preparar archivos", icon=":material/folder_zip:", key="gr_preparar", type="primary",
        help=(
            "Revisa que el corpus esté preprocesado y junta la configuración de todas las "
            "tareas. Tarda unos segundos por tarea."
        ),
    ):
        st.session_state[clave_lote] = preparar_archivos(pendientes)

    lote = st.session_state.get(clave_lote)
    if lote and lote["estado"] == "error":
        st.error(lote["detalle"])
    elif lote and lote["estado"] == "incompleto":
        st.warning(
            f"Faltan preprocesar {numero(lote['faltan'])} de {numero(lote['total'])} mensajes del corpus de "
            "la grilla, y así cada tarea preprocesaría por su cuenta en el cluster. Corré "
            "primero una tarea de solo preprocesamiento con el mismo corpus y pipeline, y "
            "volvé a preparar los archivos.",
            icon=":material/hourglass_empty:",
        )
        return
    elif lote and lote["ids"] != pendientes:
        st.caption("Las tareas pendientes cambiaron: prepará los archivos de nuevo.")
    elif lote:
        csv = f"run_{pendientes[0]}_textos.csv"
        col_csv, col_tar = st.columns(2)
        col_csv.link_button(
            csv, f"{API_PUBLICA}/runs/{pendientes[0]}/exportar/textos",
            icon=":material/download:", width="stretch",
        )
        col_tar.download_button(
            grilla.tar_de_configs(elegida), icon=":material/download:", data=lote["tar"],
            file_name=grilla.tar_de_configs(elegida), mime="application/x-tar",
            width="stretch", key="gr_bajar_tar",
        )
        st.caption(
            f"El CSV tiene los {numero(lote['total'])} textos ya preprocesados y sirve para toda la "
            "grilla. Van a tu carpeta de descargas: si ya tenías alguno con el mismo nombre, "
            "borralo antes. No hace falta descomprimir el TAR: se sube directo al cluster."
        )

    # Las que usan el mismo modelo de embeddings los calculan una sola vez en el
    # cluster: el bloque de lanzar las encadena.
    instancias, _ = fetch("/model-instances")
    params_por_mi = {i["id_mi"]: i.get("params_mi") or {} for i in instancias or []}
    embeddings = {
        r["id_r"]: params_por_mi.get(r.get("id_mi"), {}).get("embeddings")
        for r in tareas if r["id_r"] in pendientes
    }
    pasos = grilla.armar_pasos_lote(
        elegida, pendientes, usuario or "<tu_usuario>", carpeta_local(),
        comparten=grilla.grupos_por_embeddings(pendientes, embeddings),
    )
    for n_paso, paso in enumerate(pasos, 2):
        _render_paso(n_paso, paso, pendientes[0])

    st.markdown(f"**{len(pasos) + 2}. Importalos**")
    modo = st.radio(
        "Qué vas a subir", [IMPORTAR_TAR, IMPORTAR_ZIPS], horizontal=True, key="gr_modo_importar",
        help=(
            "El TAR entero se lee sin descomprimirlo. Los zips sueltos sirven para "
            "importar solo algunos, o los que bajaste uno por uno."
        ),
    )
    # El contador vacía el uploader después de importar.
    tanda = st.session_state.get("gr_tanda", 0)
    ayuda = "Cada uno se importa en su tarea, que queda FINISHED con sus tópicos."
    if modo == IMPORTAR_TAR:
        tar = st.file_uploader(
            f"Subí `{grilla.tar_de_resultados(elegida)}`", type="tar",
            key=f"gr_subir_tar_{tanda}", help=f"Tal como se bajó, sin descomprimir. {ayuda}",
        )
        hay_algo = tar is not None
    else:
        st.caption("Si todavía no los sacaste del TAR, en tu PC:")
        st.code(grilla.comando_extraer(elegida, carpeta_local()), language="powershell")
        zips = st.file_uploader(
            "Subí los `run_<id>_modelo.zip` de la grilla", type="zip",
            accept_multiple_files=True, key=f"gr_subir_{tanda}", help=ayuda,
        )
        hay_algo = bool(zips)

    if st.button("Importar", icon=":material/upload:", key="gr_importar", disabled=not hay_algo,
                 width="stretch"):
        if modo == IMPORTAR_TAR:
            with st.spinner(f"Leyendo {tar.name}…", show_time=True):
                archivos, avisos = grilla.zips_de_tar(tar.getvalue())
            resultados = [("error", aviso) for aviso in avisos]
        else:
            archivos, resultados = [(z.name, z.getvalue()) for z in zips], []
        resultados += importar_resultados(archivos, pendientes)
        st.session_state["gr_importados"] = (elegida, resultados)
        st.session_state["gr_tanda"] = tanda + 1
        st.rerun()


tab_nueva, tab_cluster = st.tabs(["Nueva grilla", "Ver grillas"])
with tab_nueva:
    render_nueva()
with tab_cluster:
    render_grillas()
