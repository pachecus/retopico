"""
Página: Modelado — Algoritmos e Instancias.

Estructura de la página (2 tabs de primer nivel, con sub-tabs adentro):

- Instancias
    - Ver:            Listado (tarjetas o tabla) de las instancias ya configuradas 
                         (tabla `model_instance`). Muestra el nombre dado por el usuario, 
                         el algoritmo del que deriva, y permite ver los hiperparámetros 
                         elegidos (`params_mi`). Se muestran los no entrenados primero, 
                         con un botón para generar un Run de entrenamiento.

    - Crear:          Alta de una nueva instancia. El usuario elige un Modelo
                         de un selectbox, y dinámicamente se le presenta un formulario 
                         generado a partir de los `params_mdl` de dicho algoritmo para 
                         llenar los valores de los hiperparámetros.

    - Editar:         Modificar el nombre (`name_mi`) de una instancia existente, 
                         ver/editar sus parámetros o eliminarla (siempre y cuando no esté 
                         asociada ya a un Run en curso/finalizado).

- Modelos
    - Ver:            Catálogo (tarjetas) de los algoritmos soportados 
                         por el sistema (leídos de la tabla `model`). Muestra nombre, 
                         descripción, si es entrenable y un modal/expander con 
                         el esquema de los hiperparámetros que soporta (`params_mdl`).

    - Crear:          Alta de un nuevo modelo. El usuario crea un Modelo
                          con un nombre, descripción y un esquema de hiperparámetros 
                          (JSON Schema) que luego se usará para generar los formularios 
                          de las instancias.
                          Debe incluir un cartel que indique que es para debug.

    - Editar:         Modificar o eliminar un modelo existente, 
                         (siempre y cuando no esté asociado ya a una instancia).
                         Debe incluir un cartel que indique que es para debug.

Nota de Diseño:
La ejecución de estas instancias (entrenamiento o inferencia, tabla `run`) 
se realiza desde la sección de 'Tareas', por lo que esta página se 
limita estrictamente a la definición paramétrica (el catálogo de opciones).
"""

import os
import sys
import streamlit as st

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from components.sidebar import render_sidebar
from components.api import fetch
from components.ui import guardar_toast, mostrar_toast_guardado, param_chips, value_text

st.set_page_config(
    page_title="Modelos · ReTópico",
    page_icon="static/retopico_icono.svg",
    layout="wide",
    initial_sidebar_state="expanded",
)

render_sidebar()
mostrar_toast_guardado()


def _selector_de_prompt(label: str, ayuda: str, st_key: str, inicial: str | None) -> str | None:
    """Un parámetro marcado `"x-catalogo": "prompts"` en el schema (el `prompt` del
    modelo LLM) se elige de los prompts del catálogo, no se escribe a mano.
    Devuelve el id elegido, o None si el catálogo está vacío o no se pudo leer."""
    prompts, err = fetch("/prompts")
    if err:
        st.error(f"{label}: no se pudo leer el catálogo de prompts: {err}")
        return None
    # Con la estrategia a la vista: es la forma del proceso que va a usar la instancia.
    validos = {p["id"]: f"{p['nombre']} ({p['id']}) · estrategia {p.get('estrategia')}"
               for p in prompts if "error" not in p}
    if not validos:
        st.warning(
            f"{label}: no hay prompts en el catálogo. Creá o importá uno en la página "
            "Prompts y volvé.",
            icon=":material/warning:",
        )
        st.page_link("pages/Prompts.py", label="Ir a Prompts", icon=":material/edit_note:")
        return None
    if st.session_state.get(st_key) not in validos:
        st.session_state[st_key] = inicial if inicial in validos else next(iter(validos))
    elegido = st.selectbox(
        label, list(validos), format_func=lambda i: validos[i], help=ayuda, key=st_key,
    )
    # Qué hace la estrategia del prompt elegido, en una línea; el detalle está en
    # la página Prompts.
    estrategia = next(p.get("estrategia") for p in prompts if p["id"] == elegido)
    formato, _ = fetch("/prompt-variables")
    resumen = ((formato or {}).get("explicaciones", {}).get(estrategia) or {}).get("resumen")
    if resumen:
        st.caption(f"Estrategia **{estrategia}**: {resumen} El detalle, en la página Prompts.")
    return elegido


# ── Contenido ─────────────────────────────────────────────────────────────────
st.title("Modelos")
st.caption(
    "Los algoritmos de topic modeling y sus instancias: cada instancia es un modelo "
    "base con un juego de hiperparámetros, y es lo que corre una tarea."
)

# ── Pestañas Principales ──────────────────────────────────────────────────────
def _searchable(inst: dict) -> str:
    """El texto en el que busca "Buscar instancia": nombre, modelo y cada
    parámetro como `parámetro=valor`, todo en minúsculas."""
    params = " ".join(f"{k}={v}" for k, v in (inst.get("params_mi") or {}).items())
    return f"{inst.get('name_mi', '')} {inst.get('name_mdl', '')} {params}".lower()


# Instancias que se muestran de cada modelo de una vez (y cuántas suma "Ver más").
INSTANCES_PAGE = 20

TAB_INSTANCIAS, TAB_MODELOS = "Instancias", "Modelos"
TAB_INST_VER, TAB_INST_CREAR, TAB_INST_EDITAR = "Ver", "Crear", "Editar"



def _go_create_instance(id_mdl: int) -> None:
    """"Crear instancia de este modelo" (pestaña Modelos) salta a Instancias →
    Crear con el modelo elegido. Va en el callback del botón: escribir la
    pestaña durante la corrida no la mueve si el usuario la había tocado."""
    st.session_state["modelos_tab"] = TAB_INSTANCIAS
    st.session_state["modelos_inst_tab"] = TAB_INST_CREAR
    st.session_state["_default_id_mdl"] = id_mdl


# Con la key, las pestañas guardan cuál está abierta (switchear reejecuta la
# página) y se pueden elegir desde el código.
tab_instancias, tab_modelos = st.tabs([TAB_INSTANCIAS, TAB_MODELOS],
                                      key="modelos_tab", on_change="rerun")

# ══════════════════════════════════════════════════════════════════════════
# TAB PRINCIPAL: Instancias
# ══════════════════════════════════════════════════════════════════════════
with tab_instancias:
    sub_inst_ver, sub_inst_crear, sub_inst_editar = st.tabs(
        [TAB_INST_VER, TAB_INST_CREAR, TAB_INST_EDITAR],
        key="modelos_inst_tab", on_change="rerun",
    )
    
    with sub_inst_ver:
        c1, c2 = st.columns([8, 1], vertical_alignment="center")
        c1.subheader(":violet[:material/tune:] Instancias configuradas")
        c2.button("Recargar", icon=":material/refresh:", key="btn_reload_inst", width="stretch")

        with st.spinner("Cargando instancias..."):
            instancias, error_inst = fetch("/model-instances")

        if error_inst:
            st.error(f"Error al cargar instancias: {error_inst}")
        elif not instancias:
            st.info("No hay instancias creadas. Andá a la pestaña 'Crear' para configurar una.",
                    icon=":material/info:")
        else:
            # Con cientos de instancias (una grilla entera por modelo), buscar es la
            # forma de llegar a una: por nombre, modelo o valor de parámetro.
            query = st.text_input(
                "Buscar instancia",
                placeholder="ej. bge-m3, mcs=120, num_topics=50",
                help="Busca en el nombre, en el modelo y en los parámetros (escritos como "
                     "parámetro=valor). Varias palabras: tienen que estar todas.",
                key="inst_buscar",
            ).strip().lower()
            if query:
                words = query.split()
                instancias = [
                    inst for inst in instancias
                    if all(w in _searchable(inst) for w in words)
                ]
                if not instancias:
                    st.info(f"Ninguna instancia coincide con «{query}».", icon=":material/search_off:")

            # Agrupar instancias por modelo base
            from collections import defaultdict
            modelos_agrupados = defaultdict(list)
            for inst in instancias:
                modelos_agrupados[inst["id_mdl"]].append(inst)

            # Mostrar cada grupo
            for id_mdl, grupo_instancias in modelos_agrupados.items():
                # Tomamos los datos del modelo base de la primera instancia del grupo
                info_modelo = grupo_instancias[0]
                trainable = ":violet-badge[entrenable]" if info_modelo.get("trainable_mdl") else ":gray-badge[pre-entrenado]"
                titulo_expander = (f"**{info_modelo['name_mdl']}** {trainable} "
                                   f":gray[· {len(grupo_instancias)} instancia(s)]")

                # Con una búsqueda, los grupos que quedan se abren solos.
                with st.expander(titulo_expander, expanded=bool(query), icon=":material/model_training:"):
                    st.caption(info_modelo.get("desc_mdl", "Sin descripción"))

                    # Mostrar las instancias de este modelo
                    # Un modelo puede tener cientos de instancias (una grilla entera):
                    # las primeras y un "Ver más", como en la cola de Tareas.
                    limit_key = f"inst_limite_{id_mdl}"
                    limit = st.session_state.get(limit_key, INSTANCES_PAGE)
                    for inst in grupo_instancias[:limit]:
                        with st.container(border=True, key=f"inst_{inst['id_mi']}"):
                            st.markdown(f":gray[#{inst['id_mi']}] **{inst['name_mi']}**")
                            params_mi = inst.get("params_mi") or {}
                            if not params_mi:
                                st.caption("Esta instancia no tiene hiperparámetros configurados.")
                            else:
                                # Todos, en las fichas de "Cómo se hizo" (Tópicos); un
                                # valor vacío es el default del modelo.
                                param_chips({k: ("default" if v is None else v) for k, v in params_mi.items()},
                                            schema=inst.get("params_mdl"), color="violet")
                            # Lógica del botón de Run
                            trainable = inst.get("trainable_mdl", False)
                            has_training = inst.get("has_training_run", False)
                            
                            if trainable and not has_training:
                                btn_label = "Generar run de entrenamiento"
                            else:
                                btn_label = "Generar run de ejecución"

                            if st.button(btn_label, icon=":material/play_arrow:", key=f"btn_run_{inst['id_mi']}"):
                                st.session_state["_default_id_mi"] = inst['id_mi']
                                st.session_state["_jump_to_encolar"] = True
                                st.switch_page("pages/Tareas.py")
                    if len(grupo_instancias) > limit:
                        st.button(f"Ver más (quedan {len(grupo_instancias) - limit})",
                                  icon=":material/expand_more:", key=f"{limit_key}_mas", width="stretch",
                                  on_click=lambda k=limit_key, n=limit: st.session_state.update({k: n + INSTANCES_PAGE}))

    with sub_inst_crear:
        st.subheader(":violet[:material/add:] Crear instancia")
        
        with st.spinner("Cargando catálogo de modelos..."):
            modelos_inst, error_inst = fetch("/models")
            
        if error_inst:
            st.error(f"Error al cargar modelos: {error_inst}")
        elif not modelos_inst:
            st.info("No hay modelos base registrados para instanciar.", icon=":material/info:")
        else:
            modelos_inst_dict = {m["id_mdl"]: m for m in modelos_inst}

            # ── Limpieza diferida tras guardar exitosamente ───────────────
            # Este bloque va FUERA del `if inst_active` para que se ejecute
            # en el rerun posterior al guardado, cuando inst_active ya es False.
            if st.session_state.get("inst_clear_form", False):
                loaded = st.session_state.get("inst_loaded_model", {})
                props_cleanup = loaded.get("params_mdl", {}).get("properties", {})
                extra_keys = ["inst_json_ready", "inst_last_signature", "inst_payload"]
                for key in ["inst_name", "inst_modelo_selector"] + extra_keys + [f"inst_p_{k}" for k in props_cleanup.keys()] + [f"inst_null_{k}" for k in props_cleanup.keys()]:
                    st.session_state.pop(key, None)
                st.session_state["inst_clear_form"] = False
                st.session_state["inst_active"] = False

                st.success("Instancia creada.", icon=":material/check_circle:")
                if st.session_state.pop("inst_was_trainable", False):
                    st.info("Este modelo es entrenable: en **Tareas** se genera su run de entrenamiento.",
                            icon=":material/lightbulb:")

            # ── Selector de modelo base ───────────────────────────────────
            def on_base_model_select():
                sid = st.session_state.get("inst_modelo_selector")
                if sid == 0:
                    st.session_state["inst_active"] = False
                    return
                st.session_state["inst_active"] = True
                st.session_state["inst_loaded_model"] = modelos_inst_dict[sid]
                # Limpiar valores previos para evitar arrastrar hiperparámetros
                for k in list(st.session_state.keys()):
                    if k.startswith("inst_p_") or k.startswith("inst_null_"):
                        st.session_state.pop(k, None)

            options_mdl = [0] + [m["id_mdl"] for m in modelos_inst]
            
            if "_default_id_mdl" in st.session_state:
                default_val = st.session_state.pop("_default_id_mdl")
                if default_val in options_mdl:
                    st.session_state["inst_modelo_selector"] = default_val
                    st.session_state["inst_active"] = True
                    st.session_state["inst_loaded_model"] = modelos_inst_dict[default_val]

            st.selectbox(
                "Seleccionar Modelo Base",
                options=options_mdl,
                format_func=lambda x: "--- Selecciona un modelo ---" if x == 0 else f"[{x}] {modelos_inst_dict[x]['name_mdl']}",
                key="inst_modelo_selector",
                on_change=on_base_model_select
            )

            if st.session_state.get("inst_active"):
                st.space("small")
                st.markdown("**Metadatos de la Instancia**")
                name_mi = st.text_input("Nombre de la Instancia", placeholder="ej. BTM Alpha Alto", key="inst_name")
                
                st.markdown("**Hiperparámetros**")
                
                modelo_seleccionado = st.session_state["inst_loaded_model"]
                params_schema = modelo_seleccionado.get("params_mdl", {})
                props = params_schema.get("properties", {})
                reqs = params_schema.get("required", [])
                
                inst_params_payload = {}


                if not props:
                    st.info("Este modelo no requiere hiperparámetros.")
                else:
                    for p_key, p_val in props.items():
                        raw_type = p_val.get("type", ["string"])
                        types_list = [raw_type] if isinstance(raw_type, str) else raw_type
                        p_type = next((t for t in types_list if t != "null"), "string")
                        is_nullable = "null" in types_list or bool(p_val.get("nullable", False))
                        
                        p_title = p_val.get("title", p_key)
                        p_desc = p_val.get("description", "")
                        is_required = p_key in reqs
                        
                        label = f"{p_title} {'*' if is_required else ''}"
                        st_key = f"inst_p_{p_key}"

                        if p_val.get("x-catalogo") == "prompts":
                            val = _selector_de_prompt(label, p_desc, st_key, p_val.get("default"))
                            if val is not None:
                                inst_params_payload[p_key] = val
                            continue
                        
                        if p_type in ["integer", "number"]:
                            step_val = 1 if p_type == "integer" else 0.1
                            format_val = None if p_type == "integer" else "%g"
                            
                            kwargs = {"step": step_val, "format": format_val, "help": p_desc, "key": st_key}
                            if "minimum" in p_val:
                                kwargs["min_value"] = (int(p_val["minimum"]) if p_type == "integer" else float(p_val["minimum"]))
                            if "maximum" in p_val:
                                kwargs["max_value"] = (int(p_val["maximum"]) if p_type == "integer" else float(p_val["maximum"]))
                                
                            if st_key not in st.session_state:
                                if "default" in p_val:
                                    st.session_state[st_key] = (int(p_val["default"]) if p_type == "integer" else float(p_val["default"]))
                                else:
                                    st.session_state[st_key] = kwargs.get("min_value", 0 if p_type == "integer" else 0.0)
                                    
                            if is_nullable:
                                null_key = f"inst_null_{p_key}"
                                if null_key not in st.session_state:
                                    st.session_state[null_key] = ("default" not in p_val)
                                    
                                col_num, col_chk = st.columns([4, 1], vertical_alignment="bottom")
                                with col_chk:
                                    is_null = st.checkbox("Null (vacío)", key=null_key)
                                with col_num:
                                    val = st.number_input(label, disabled=is_null, **kwargs)
                                    
                                if is_null:
                                    inst_params_payload[p_key] = None
                                else:
                                    inst_params_payload[p_key] = val
                            else:
                                val = st.number_input(label, **kwargs)
                                inst_params_payload[p_key] = val
                            
                        elif p_type == "boolean":
                            if "default" in p_val and st_key not in st.session_state:
                                st.session_state[st_key] = bool(p_val["default"])
                            val = st.toggle(label, help=p_desc, key=st_key)
                            inst_params_payload[p_key] = val

                        elif "enum" in p_val:
                            # Opciones cerradas: un desplegable en vez de texto libre.
                            opciones = list(p_val["enum"])
                            if st.session_state.get(st_key) not in opciones:
                                st.session_state[st_key] = p_val.get("default", opciones[0])
                            val = st.selectbox(label, opciones, help=p_desc, key=st_key)
                            inst_params_payload[p_key] = val

                        else: # string
                            if "default" in p_val and st_key not in st.session_state:
                                st.session_state[st_key] = str(p_val["default"])
                            elif is_nullable and st_key not in st.session_state:
                                st.session_state[st_key] = ""
                                
                            if is_nullable:
                                null_key = f"inst_null_{p_key}"
                                if null_key not in st.session_state:
                                    st.session_state[null_key] = ("default" not in p_val)
                                    
                                col_str, col_chk = st.columns([4, 1], vertical_alignment="bottom")
                                with col_chk:
                                    is_null = st.checkbox("Null (vacío)", key=null_key)
                                with col_str:
                                    val = st.text_input(label, disabled=is_null, help=p_desc, key=st_key)
                                    
                                if is_null:
                                    inst_params_payload[p_key] = None
                                else:
                                    inst_params_payload[p_key] = val
                            else:
                                val = st.text_input(label, help=p_desc, key=st_key)
                                inst_params_payload[p_key] = val

                # Calcular firma del estado actual para invalidar el guardado si el usuario cambia algo
                import json as _json
                inst_current_state = {"name": name_mi, "id_mdl": modelo_seleccionado["id_mdl"]}
                inst_current_state.update({k: v for k, v in inst_params_payload.items()})
                inst_current_signature = _json.dumps(inst_current_state, sort_keys=True, default=str)

                if st.session_state.get("inst_last_signature") != inst_current_signature:
                    st.session_state["inst_json_ready"] = False

                st.space("small")

                # Botones: Generar JSON (primary) + Guardar Instancia (disabled si no hay JSON listo)
                col_btn1, col_btn2 = st.columns([1, 4])
                with col_btn1:
                    gen_clicked = st.button("Generar JSON", icon=":material/data_object:", type="primary", key="inst_btn_gen")

                btn_guardar_ph = col_btn2.empty()

                if gen_clicked:
                    if not name_mi.strip():
                        st.error("El nombre de la instancia es obligatorio.")
                        st.session_state["inst_json_ready"] = False
                    else:
                        st.session_state["inst_json_ready"] = True
                        st.session_state["inst_last_signature"] = inst_current_signature
                        st.session_state["inst_payload"] = {
                            "id_mdl": modelo_seleccionado["id_mdl"],
                            "name_mi": name_mi,
                            "params_mi": inst_params_payload
                        }

                # El placeholder se llena DESPUÉS de evaluar gen_clicked para que su estado (disabled) esté actualizado
                if btn_guardar_ph.button("Guardar instancia", icon=":material/save:", disabled=not st.session_state.get("inst_json_ready", False), key="inst_btn_save"):
                    payload = st.session_state.get("inst_payload", {})
                    with st.spinner("Guardando instancia..."):
                        datos, error = fetch("/model-instances", method="POST", payload=payload)
                    if error:
                        st.error(f"Error al crear la instancia: {error}")
                    else:
                        st.session_state["inst_was_trainable"] = modelo_seleccionado.get("trainable_mdl", False)
                        st.session_state["inst_clear_form"] = True
                        st.rerun()

                if st.session_state.get("inst_json_ready", False) and gen_clicked:
                    st.success(f"¡Instancia '{name_mi}' generada exitosamente! Revisa el JSON y presiona 'Guardar Instancia'.")
                    st.json(st.session_state["inst_payload"])
                elif st.session_state.get("inst_json_ready", False):
                    # Mostrar el JSON también en reruns subsiguientes (el usuario aún no guardó)
                    st.json(st.session_state["inst_payload"])

    with sub_inst_editar:
        st.subheader(":violet[:material/edit:] Editar o borrar una instancia")
        
        with st.spinner("Cargando instancias..."):
            instancias_edit, error_edit = fetch("/model-instances")
            
        if error_edit:
            st.error(error_edit)
        elif not instancias_edit:
            st.info("No hay instancias registradas para editar.", icon=":material/info:")
        else:
            instancias_dict = {i["id_mi"]: i for i in instancias_edit}
            
            # ── Limpieza diferida tras guardar/borrar exitosamente ───────────────
            if st.session_state.get("ie_clear_form", False):
                loaded = st.session_state.get("ie_loaded_inst", {})
                props_cleanup = loaded.get("params_mdl", {}).get("properties", {})
                extra_keys = ["ie_json_ready", "ie_last_signature", "ie_payload", "ie_name", "ie_selector_ui"]
                for key in extra_keys + [f"ie_p_{k}" for k in props_cleanup.keys()] + [f"ie_null_{k}" for k in props_cleanup.keys()]:
                    st.session_state.pop(key, None)
                st.session_state["ie_clear_form"] = False
                st.session_state["ie_active"] = False

            def on_inst_select():
                sid = st.session_state.get("ie_selector_ui")
                if sid == 0:
                    st.session_state["ie_active"] = False
                    return
                st.session_state["ie_active"] = True
                st.session_state["ie_loaded_inst"] = instancias_dict[sid]
                
                st.session_state["ie_original_json"] = {
                    "name_mi": instancias_dict[sid]["name_mi"],
                    "params_mi": instancias_dict[sid].get("params_mi") or {}
                }
                
                # Inicializar el nombre desde la BD si no existe en session_state (forzando reset al cambiar selector)
                st.session_state["ie_name"] = instancias_dict[sid]["name_mi"]
                
                # Para los hiperparámetros, borramos las keys anteriores de session_state
                # para que se reinicialicen con los valores de la base de datos
                for k in list(st.session_state.keys()):
                    if k.startswith("ie_p_") or k.startswith("ie_null_"):
                        st.session_state.pop(k, None)
                st.session_state["ie_json_ready"] = False
                st.session_state.pop("ie_last_signature", None)
                
            st.selectbox(
                "Seleccionar Instancia",
                options=[0] + [i["id_mi"] for i in instancias_edit],
                format_func=lambda x: "--- Selecciona una instancia ---" if x == 0 else f"[{x}] {instancias_dict[x]['name_mi']} (Modelo: {instancias_dict[x]['name_mdl']})",
                key="ie_selector_ui",
                on_change=on_inst_select
            )
            
            if st.session_state.get("ie_active"):
                inst_loaded = st.session_state["ie_loaded_inst"]
                st.space("small")
                st.markdown("**Metadatos de la Instancia**")
                name_ie = st.text_input("Nombre de la Instancia", key="ie_name")
                
                st.markdown("**Hiperparámetros**")
                params_schema = inst_loaded.get("params_mdl", {})
                props = params_schema.get("properties", {})
                saved_params = inst_loaded.get("params_mi") or {}
                
                ie_params_payload = {}
                
                if not props:
                    st.info("Este modelo no requiere hiperparámetros.")
                else:
                    for p_key, p_val in props.items():
                        raw_type = p_val.get("type", ["string"])
                        types_list = [raw_type] if isinstance(raw_type, str) else raw_type
                        p_type = next((t for t in types_list if t != "null"), "string")
                        is_nullable = "null" in types_list or bool(p_val.get("nullable", False))
                        
                        p_title = p_val.get("title", p_key)
                        p_desc = p_val.get("description", "")
                        req_tag = "*" if p_key in params_schema.get("required", []) else ""
                        label = f"{p_title} {req_tag}"
                        
                        st_key = f"ie_p_{p_key}"
                        # Obtener valor inicial: priorizar valor guardado en BD, sino default del schema.
                        # Un null guardado en un parámetro nulleable es un valor (automático), no un faltante.
                        initial_val = saved_params.get(p_key)
                        null_guardado = is_nullable and p_key in saved_params
                        if initial_val is None and "default" in p_val and not null_guardado:
                            initial_val = p_val["default"]

                        if p_val.get("x-catalogo") == "prompts":
                            val = _selector_de_prompt(label, p_desc, st_key, initial_val)
                            if val is not None:
                                ie_params_payload[p_key] = val
                            continue
                            
                        if p_type in ["integer", "number"]:
                            step_val = 1 if p_type == "integer" else 0.1
                            format_val = None if p_type == "integer" else "%g"
                            
                            kwargs = {"step": step_val, "format": format_val, "help": p_desc, "key": st_key}
                            if "minimum" in p_val:
                                kwargs["min_value"] = (int(p_val["minimum"]) if p_type == "integer" else float(p_val["minimum"]))
                            if "maximum" in p_val:
                                kwargs["max_value"] = (int(p_val["maximum"]) if p_type == "integer" else float(p_val["maximum"]))
                                
                            if st_key not in st.session_state:
                                if initial_val is not None:
                                    st.session_state[st_key] = (int(initial_val) if p_type == "integer" else float(initial_val))
                                else:
                                    st.session_state[st_key] = kwargs.get("min_value", 0 if p_type == "integer" else 0.0)
                                    
                            if is_nullable:
                                null_key = f"ie_null_{p_key}"
                                if null_key not in st.session_state:
                                    st.session_state[null_key] = (initial_val is None)
                                    
                                col_num, col_chk = st.columns([4, 1], vertical_alignment="bottom")
                                with col_chk:
                                    is_null = st.checkbox("Null (vacío)", key=null_key)
                                with col_num:
                                    val = st.number_input(label, disabled=is_null, **kwargs)
                                    
                                if is_null:
                                    ie_params_payload[p_key] = None
                                else:
                                    ie_params_payload[p_key] = val
                            else:
                                val = st.number_input(label, **kwargs)
                                ie_params_payload[p_key] = val
                            
                        elif p_type == "boolean":
                            if st_key not in st.session_state:
                                st.session_state[st_key] = bool(initial_val) if initial_val is not None else False
                            val = st.toggle(label, help=p_desc, key=st_key)
                            ie_params_payload[p_key] = val

                        elif "enum" in p_val:
                            opciones = list(p_val["enum"])
                            if st.session_state.get(st_key) not in opciones:
                                st.session_state[st_key] = initial_val if initial_val in opciones else opciones[0]
                            val = st.selectbox(label, opciones, help=p_desc, key=st_key)
                            ie_params_payload[p_key] = val

                        else: # string
                            if st_key not in st.session_state:
                                st.session_state[st_key] = str(initial_val) if initial_val is not None else ""
                                
                            if is_nullable:
                                null_key = f"ie_null_{p_key}"
                                if null_key not in st.session_state:
                                    st.session_state[null_key] = (initial_val is None)
                                    
                                col_str, col_chk = st.columns([4, 1], vertical_alignment="bottom")
                                with col_chk:
                                    is_null = st.checkbox("Null (vacío)", key=null_key)
                                with col_str:
                                    val = st.text_input(label, disabled=is_null, help=p_desc, key=st_key)
                                    
                                if is_null:
                                    ie_params_payload[p_key] = None
                                else:
                                    ie_params_payload[p_key] = val
                            else:
                                val = st.text_input(label, help=p_desc, key=st_key)
                                ie_params_payload[p_key] = val
                            
                import json as _json
                ie_current_state = {"name": name_ie}
                ie_current_state.update({k: v for k, v in ie_params_payload.items()})
                ie_current_signature = _json.dumps(ie_current_state, sort_keys=True, default=str)
                
                if st.session_state.get("ie_last_signature") != ie_current_signature:
                    st.session_state["ie_json_ready"] = False
                    
                st.space("small")
                
                col_gen, col_del = st.columns([1, 1])
                
                with col_gen:
                    gen_clicked_ie = st.button("Generar nuevo JSON", icon=":material/data_object:", key="ie_btn_gen", width="stretch")
                    
                with col_del:
                    with st.popover("Eliminar instancia", icon=":material/delete:", help="Pide confirmación", width="stretch"):
                        st.error("¿Estás seguro de que deseas eliminar esta instancia? Si está siendo usada por un Run, la base de datos rechazará la operación.", icon=":material/warning:")
                        if st.button("Sí, Eliminar Definitivamente", type="primary", key="ie_btn_del_confirm"):
                            with st.spinner("Borrando..."):
                                datos, error = fetch(f"/model-instances/{inst_loaded['id_mi']}", method="DELETE")
                            if error:
                                st.error(f"Error al borrar: {error}")
                            else:
                                guardar_toast("Instancia borrada.", icon=":material/check_circle:")
                                st.session_state["ie_clear_form"] = True
                                st.rerun()
                
                if gen_clicked_ie:
                    if not name_ie.strip():
                        st.error("El nombre de la instancia es obligatorio.")
                        st.session_state["ie_json_ready"] = False
                    else:
                        st.session_state["ie_json_ready"] = True
                        st.session_state["ie_last_signature"] = ie_current_signature
                        st.session_state["ie_payload"] = {
                            "name_mi": name_ie,
                            "params_mi": ie_params_payload
                        }
                        
                if st.session_state.get("ie_json_ready", False):
                    if gen_clicked_ie:
                        st.success(f"¡Cambios listos! Revisa el JSON y presiona 'Guardar Cambios'.")
                    
                    import difflib
                    original_schema = st.session_state.get("ie_original_json", {})
                    new_schema = st.session_state.get("ie_payload", {})
                    
                    orig_str = _json.dumps(original_schema, indent=2).splitlines()
                    new_str = _json.dumps(new_schema, indent=2).splitlines()
                    
                    diff = list(difflib.unified_diff(orig_str, new_str, fromfile="Original", tofile="Modificado", lineterm=""))
                    
                    with st.expander("Ver diferencias", expanded=True, icon=":material/difference:"):
                        if not diff:
                            st.info("No hay modificaciones en la instancia.")
                        else:
                            st.code("\n".join(diff), language="diff")
                if st.session_state.get("ie_json_ready", False):
                    if st.button("Guardar cambios", icon=":material/save:", width="stretch", key="ie_btn_save"):
                        payload = st.session_state.get("ie_payload", {})
                        with st.spinner("Actualizando instancia..."):
                            datos, error = fetch(f"/model-instances/{inst_loaded['id_mi']}", method="PATCH", payload=payload)
                        if error:
                            st.error(f"Error al actualizar la instancia: {error}")
                        else:
                            guardar_toast("Instancia actualizada.", icon=":material/check_circle:")
                            st.session_state["ie_clear_form"] = True
                            st.rerun()

# ══════════════════════════════════════════════════════════════════════════
# TAB PRINCIPAL: Modelos
# ══════════════════════════════════════════════════════════════════════════
with tab_modelos:
    sub_mod_ver, sub_mod_crear, sub_mod_editar = st.tabs(["Ver", "Crear", "Editar"], key="modelos_mod_tab")
    
    with sub_mod_ver:
        c1, c2 = st.columns([8, 1], vertical_alignment="center")
        c1.subheader(":violet[:material/model_training:] Modelos soportados")
        # El simple hecho de clickear el botón hace que Streamlit recargue el script y vuelva a hacer el fetch
        c2.button("Recargar", icon=":material/refresh:", key="btn_reload_models", width="stretch")
        
        with st.spinner("Cargando catálogo de modelos..."):
            modelos, error = fetch("/models")
            
        if error:
            st.error(f"Error al cargar modelos: {error}")
        elif not modelos:
            st.info("No hay modelos base registrados. Andá a la pestaña 'Crear' para agregar uno.",
                    icon=":material/info:")
        else:
            # Mostramos los modelos en orden inverso (más reciente primero)
            for modelo in reversed(modelos):
                with st.container(border=True, key=f"tarjeta_modelo_{modelo['id_mdl']}"):
                    trainable = (":violet-badge[entrenable]" if modelo.get("trainable_mdl")
                                 else ":gray-badge[pre-entrenado]")
                    st.markdown(f"#### :violet[{modelo['name_mdl']}] {trainable}")
                    st.caption(modelo.get("desc_mdl") or "Sin descripción")
                    # Expander de hiperparámetros
                    params = modelo.get("params_mdl", {})
                    props = params.get("properties", {})
                    
                    if not props:
                        st.info("Este modelo no requiere hiperparámetros configurables.")
                    else:
                        # Una fila por parámetro: se compara de un vistazo qué
                        # pide cada modelo y con qué default.
                        with st.expander(f"Hiperparámetros configurables ({len(props)})", icon=":material/tune:"):
                            required = set(params.get("required", []))
                            st.dataframe(
                                [{
                                    "Parámetro": f"{k}{' *' if k in required else ''}",
                                    "Qué es": v.get("title", k),
                                    "Tipo": ", ".join(v["type"]) if isinstance(v.get("type"), list) else str(v.get("type", "—")),
                                    "Default": "—" if "default" not in v else value_text(v["default"]),
                                    "Mín.": value_text(v["minimum"]) if "minimum" in v else "—",
                                    "Máx.": value_text(v["maximum"]) if "maximum" in v else "—",
                                    "Descripción": v.get("description", ""),
                                } for k, v in props.items()],
                                hide_index=True,
                                width="stretch",
                                column_config={"Descripción": st.column_config.TextColumn(width="large")},
                            )
                            st.caption(r"\* obligatorio")

                    st.button(f"Crear instancia de {modelo['name_mdl']}", icon=":material/add:",
                              key=f"btn_cta_{modelo['id_mdl']}",
                              help="Ir a la pestaña de 'Crear Instancia'",
                              on_click=_go_create_instance, args=(modelo['id_mdl'],))
        
    with sub_mod_crear:
        st.subheader(":violet[:material/add:] Crear modelo base")
        st.warning("**Zona de debug:** crear un modelo acá requiere implementarlo en el backend para que funcione.",
                   icon=":material/construction:")
        
        # 1. Limpieza diferida del formulario (flag)
        if st.session_state.get("mb_clear_form", False):
            # pop() y no asignación directa: Streamlit prohíbe escribir en
            # una clave que ya está registrada como widget en el mismo ciclo.
            keys_to_clear = ["mb_name", "mb_desc", "mb_params", "mb_counter", "mb_json_ready", "mb_last_signature", "mb_payload"]
            for k in list(st.session_state.keys()):
                if k in keys_to_clear or k.startswith("mb_p_"):
                    st.session_state.pop(k, None)
                    
            st.session_state["mb_params"] = []
            st.session_state["mb_counter"] = 0
            st.session_state["mb_clear_form"] = False

            st.success("Modelo guardado. En la pestaña 'Ver' está el catálogo.", icon=":material/check_circle:")
            
        # 2. Estado inicial del Form Builder
        if "mb_params" not in st.session_state:
            st.session_state["mb_params"] = []
        if "mb_counter" not in st.session_state:
            st.session_state["mb_counter"] = 0
            
        # 3. Metadatos del Modelo
        with st.container(border=True):
            st.markdown("**Metadatos del Modelo**")
            name_mdl = st.text_input("Nombre del Modelo", placeholder="ej. BTM", key="mb_name")
            desc_mdl = st.text_area("Descripción", placeholder="Explica para qué sirve...", key="mb_desc", height=100)
            trainable_mdl = st.checkbox("Entrenable", value=True, key="mb_trainable")
        
            # Callbacks para evitar pérdida de estado (garbage collection de Streamlit)
            def add_param_callback():
                pid = st.session_state["mb_counter"]
                st.session_state["mb_counter"] += 1
                st.session_state[f"mb_p_key_{pid}"] = ""
                st.session_state[f"mb_p_title_{pid}"] = ""
                st.session_state[f"mb_p_type_{pid}"] = "Int"
                st.session_state[f"mb_p_desc_{pid}"] = ""
                st.session_state[f"mb_p_hdef_{pid}"] = False
                st.session_state[f"mb_p_hmin_{pid}"] = False
                st.session_state[f"mb_p_hmax_{pid}"] = False
                st.session_state[f"mb_p_null_{pid}"] = False
                st.session_state["mb_params"].append({"id": pid})

            def del_param_callback(index, pid):
                for k in list(st.session_state.keys()):
                    if k.startswith(f"mb_p_") and k.endswith(f"_{pid}"):
                        del st.session_state[k]
                st.session_state["mb_params"].pop(index)

            # 3. Form Builder (Parámetros)
            st.markdown("**Configuración de Hiperparámetros**")
            
            # Botón para agregar un nuevo parámetro
            st.button("Agregar parámetro", icon=":material/add:", on_click=add_param_callback)

            # Renderizar cada parámetro agregado
            for i, param in enumerate(st.session_state["mb_params"]):
                pid = param["id"]
                
                # Leemos el estado ACTUAL para el título del expander para que no tenga lag
                current_title = st.session_state.get(f"mb_p_title_{pid}", "")
                current_type_ui = st.session_state.get(f"mb_p_type_{pid}", "Int")
                expander_title = f"Parámetro: {current_title if current_title else 'Nuevo'} ({current_type_ui})"
                
                with st.expander(expander_title, expanded=True):
                    c1, c2, c3 = st.columns([2, 2, 1])
                    
                    # Al no usar `value=`, Streamlit maneja el estado 100% de forma interna
                    c1.text_input("Identificador (Clave del JSON) *", key=f"mb_p_key_{pid}", placeholder="ej. alpha")
                    c2.text_input("Título Amigable", key=f"mb_p_title_{pid}", placeholder="ej. Alpha (Prior)")
                    
                    opciones_ui = {"Int": "integer", "Float": "number", "String": "string", "Bool": "boolean"}
                    
                    c3.selectbox("Tipo de dato", options=list(opciones_ui.keys()), key=f"mb_p_type_{pid}")
                    st.text_input("Descripción / Ayuda", key=f"mb_p_desc_{pid}")
                    
                    # Opciones específicas según el tipo
                    st.markdown("*Opciones específicas:*")
                    tipo_actual = opciones_ui[st.session_state[f"mb_p_type_{pid}"]]
                    
                    # Fila 1: Nulo (para todos los tipos)
                    row_null = st.columns([1, 1])
                    with row_null[0]:
                        st.checkbox("Puede ser nulo (Opcional)", key=f"mb_p_null_{pid}")
                    
                    # Fila 2: Valor por defecto (para todos los tipos)
                    row_def = st.columns([1, 1])
                    with row_def[0]:
                        has_def = st.checkbox("Tiene valor por defecto", key=f"mb_p_hdef_{pid}")
                    with row_def[1]:
                        if has_def:
                            if tipo_actual in ["integer", "number"]:
                                step_val = 1 if tipo_actual == "integer" else 0.1
                                format_val = None if tipo_actual == "integer" else "%g"
                                st.number_input("Valor", step=step_val, format=format_val, key=f"mb_p_def_{pid}", label_visibility="collapsed")
                            elif tipo_actual == "boolean":
                                t_col1, t_col2 = st.columns([1, 8], vertical_alignment="center")
                                with t_col1:
                                    st.toggle("Valor", key=f"mb_p_def_bool_{pid}", label_visibility="collapsed")
                                with t_col2:
                                    estado_actual = st.session_state.get(f"mb_p_def_bool_{pid}", False)
                                    st.markdown(f"*{'True' if estado_actual else 'False'}*")
                            elif tipo_actual == "string":
                                st.text_input("Valor", key=f"mb_p_def_str_{pid}", label_visibility="collapsed")
                                
                    # Fila 3: Mínimo (solo numéricos)
                    if tipo_actual in ["integer", "number"]:
                        row_min = st.columns([1, 1])
                        with row_min[0]:
                            has_min = st.checkbox("Tiene mínimo", key=f"mb_p_hmin_{pid}")
                        with row_min[1]:
                            if has_min:
                                step_val = 1 if tipo_actual == "integer" else 0.1
                                format_val = None if tipo_actual == "integer" else "%g"
                                st.number_input("Mínimo", step=step_val, format=format_val, key=f"mb_p_min_{pid}", label_visibility="collapsed")
                                
                    # Fila 4: Máximo (solo numéricos)
                    if tipo_actual in ["integer", "number"]:
                        row_max = st.columns([1, 1])
                        with row_max[0]:
                            has_max = st.checkbox("Tiene máximo", key=f"mb_p_hmax_{pid}")
                        with row_max[1]:
                            if has_max:
                                step_val = 1 if tipo_actual == "integer" else 0.1
                                format_val = None if tipo_actual == "integer" else "%g"
                                st.number_input("Máximo", step=step_val, format=format_val, key=f"mb_p_max_{pid}", label_visibility="collapsed")
                    
                    # Eliminar parámetro
                    st.button("Eliminar parámetro", icon=":material/delete:", key=f"mb_p_del_{pid}", on_click=del_param_callback, args=(i, pid))

        # Calcular firma del estado actual del formulario para invalidar el guardado si hay cambios
        current_state_dict = {
            "name": name_mdl,
            "desc": desc_mdl,
            "trainable": trainable_mdl,
        }
        for p in st.session_state["mb_params"]:
            pid = p["id"]
            for field in ["key", "title", "type", "desc", "hdef", "hmin", "hmax", "null", "def", "min", "max", "def_bool", "def_str"]:
                val = st.session_state.get(f"mb_p_{field}_{pid}")
                if val is not None:
                    current_state_dict[f"{pid}_{field}"] = val
                    
        import json
        current_signature = json.dumps(current_state_dict, sort_keys=True, default=str)
        
        if st.session_state.get("mb_last_signature") != current_signature:
            st.session_state["mb_json_ready"] = False

        st.space("small")
        
        # 4. Compilación y Guardado
        col_btn1, col_btn2 = st.columns([1, 4])
        with col_btn1:
            gen_clicked = st.button("Generar JSON", icon=":material/data_object:", type="primary")
            
        btn_guardar_ph = col_btn2.empty()
        
        if gen_clicked:
            if not name_mdl.strip():
                st.error("El nombre del modelo es obligatorio.")
                st.session_state["mb_json_ready"] = False
            else:
                schema = {"type": "object", "properties": {}, "required": []}
                is_valid = True
                
                for p in st.session_state["mb_params"]:
                    pid = p["id"]

                    p_key = st.session_state.get(f"mb_p_key_{pid}", "").strip()
                    if not p_key:
                        st.error("Existe un parametro sin identificador. Será ignorado.")
                        is_valid = False
                        break

                    p_title = st.session_state.get(f"mb_p_title_{pid}", "").strip()
                    if not p_title:
                        st.error(f"El parámetro '{p_key}' no tiene título. Será ignorado.")
                        is_valid = False
                        break
                        
                    p_type = opciones_ui[st.session_state[f"mb_p_type_{pid}"]]
                    prop = {}
                    
                    prop["title"] = p_title
                    
                    p_desc = st.session_state.get(f"mb_p_desc_{pid}", "").strip()
                    prop["description"] = p_desc
                    
                    if st.session_state.get(f"mb_p_hdef_{pid}"):
                        if p_type in ["integer", "number"]:
                            val = st.session_state.get(f"mb_p_def_{pid}", 0)
                            prop["default"] = int(val) if p_type == "integer" else float(val)
                        elif p_type == "boolean":
                            prop["default"] = bool(st.session_state.get(f"mb_p_def_bool_{pid}", False))
                        elif p_type == "string":
                            prop["default"] = str(st.session_state.get(f"mb_p_def_str_{pid}", ""))
                            
                    if p_type in ["integer", "number"] and st.session_state.get(f"mb_p_hmin_{pid}"):
                        val_min = st.session_state.get(f"mb_p_min_{pid}", 0)
                        prop["minimum"] = int(val_min) if p_type == "integer" else float(val_min)
                        
                    if p_type in ["integer", "number"] and st.session_state.get(f"mb_p_hmax_{pid}"):
                        val_max = st.session_state.get(f"mb_p_max_{pid}", 0)
                        prop["maximum"] = int(val_max) if p_type == "integer" else float(val_max)
                        
                    is_nullable = st.session_state.get(f"mb_p_null_{pid}", False)
                    prop["type"] = [p_type, "null"] if is_nullable else [p_type]
                    prop["nullable"] = is_nullable
                    
                    schema["properties"][p_key] = prop
                    
                    if not is_nullable:
                        schema["required"].append(p_key)
                        
                if is_valid:
                    st.session_state["mb_json_ready"] = True
                    st.session_state["mb_last_signature"] = current_signature
                    st.session_state["mb_payload"] = {
                        "name_mdl": name_mdl,
                        "desc_mdl": desc_mdl,
                        "trainable_mdl": trainable_mdl,
                        "params_mdl": schema
                    }
                else:
                    st.session_state["mb_json_ready"] = False
                    
        # El placeholder se llena DESPUÉS de evaluar gen_clicked para que su estado (disabled) esté actualizado
        if btn_guardar_ph.button("Guardar modelo", icon=":material/save:", disabled=not st.session_state.get("mb_json_ready", False)):
            st.json(st.session_state.get("mb_payload", {}))
            payload = st.session_state.get("mb_payload", {})
            with st.spinner("Guardando en la base de datos..."):
                datos, error = fetch("/models", method="POST", payload=payload)
            if error:
                st.error(f"Error al guardar: {error}")
            else:
                # Encendemos la flag para que en la próxima recarga (al inicio) se vacíen los componentes
                st.session_state["mb_clear_form"] = True
                
                # Forzar recarga de la página para aplicar la limpieza
                st.rerun()
            
        if st.session_state.get("mb_json_ready", False) and gen_clicked:
            st.success(f"¡Modelo '{name_mdl}' generado exitosamente! Revisa el JSON y presiona 'Guardar Modelo'.")
            st.json(st.session_state["mb_payload"])
        
    with sub_mod_editar:
        st.subheader(":violet[:material/edit:] Editar o borrar un modelo base")
        
        # 1. Limpieza diferida (flag) tras guardar o borrar exitosamente
        if st.session_state.get("me_clear_form", False):
            # pop() y no asignación directa: Streamlit prohíbe escribir en
            # una clave que ya está registrada como widget en el mismo ciclo.
            keys_to_delete = ["me_selector_ui", "me_name", "me_desc", "me_trainable", "me_loaded_id", "me_original_json", "me_payload", "me_json_ready", "me_params", "me_counter", "me_last_signature"]
            for k in list(st.session_state.keys()):
                if k.startswith("me_p_") or k in keys_to_delete:
                    st.session_state.pop(k, None)
            st.session_state["me_active"] = False
            st.session_state["me_clear_form"] = False
            
        st.warning("**Zona de debug:** editar un modelo puede romper sus instancias si cambia el schema.",
                   icon=":material/construction:")
        with st.spinner("Cargando catálogo..."):
            modelos_edit, error_edit = fetch("/models")
            
        if error_edit:
            st.error(error_edit)
        elif not modelos_edit:
            st.info("No hay modelos registrados para editar.", icon=":material/info:")
        else:
            modelos_dict = {m["id_mdl"]: m for m in modelos_edit}
            
            def on_model_select():
                sid = st.session_state.get("me_selector_ui")
                if sid == 0:
                    st.session_state["me_active"] = False
                    return
                
                m = modelos_dict[sid]
                st.session_state["me_active"] = True
                st.session_state["me_loaded_id"] = sid
                
                # Metadata
                st.session_state["me_name"] = m.get("name_mdl", "")
                st.session_state["me_desc"] = m.get("desc_mdl", "")
                st.session_state["me_trainable"] = bool(m.get("trainable_mdl", True))
                
                # Guardamos el estado original completo para el diff posterior
                st.session_state["me_original_json"] = {
                    "name_mdl": m.get("name_mdl", ""),
                    "desc_mdl": m.get("desc_mdl", ""),
                    "trainable_mdl": bool(m.get("trainable_mdl", True)),
                    "params_mdl": m.get("params_mdl", {})
                }
                
                # Limpiar parametros viejos si existían
                for k in list(st.session_state.keys()):
                    if k.startswith("me_p_"):
                        del st.session_state[k]
                        
                # Reconstruir parametros (Ingeniería Inversa)
                params = m.get("params_mdl", {})
                props = params.get("properties", {})
                reqs = params.get("required", [])
                
                me_params = []
                counter = 0
                for p_key, p_val in props.items():
                    pid = counter
                    counter += 1
                    
                    me_params.append({"id": pid})
                    st.session_state[f"me_p_key_{pid}"] = p_key
                    # Clave original, para recuperar al guardar los campos que el formulario no edita (ej. enum)
                    st.session_state[f"me_p_orig_{pid}"] = p_key
                    st.session_state[f"me_p_title_{pid}"] = p_val.get("title", p_key)
                    st.session_state[f"me_p_desc_{pid}"] = p_val.get("description", "")
                    
                    raw_type = p_val.get("type", ["string"])
                    types_list = [raw_type] if isinstance(raw_type, str) else raw_type
                    base_type = next((t for t in types_list if t != "null"), "string")
                    is_nullable = "null" in types_list or bool(p_val.get("nullable", False))
                    
                    # Mapeo inverso de JSON Schema al Form Builder
                    if base_type == "integer": type_ui = "Int"
                    elif base_type == "number": type_ui = "Float"
                    elif base_type == "boolean": type_ui = "Bool"
                    else: type_ui = "String"
                    
                    st.session_state[f"me_p_type_{pid}"] = type_ui
                    
                    has_def = "default" in p_val
                    st.session_state[f"me_p_hdef_{pid}"] = has_def
                    if has_def:
                        if type_ui in ["Int", "Float"]:
                            st.session_state[f"me_p_def_{pid}"] = p_val["default"]
                        elif type_ui == "Bool":
                            st.session_state[f"me_p_def_bool_{pid}"] = p_val["default"]
                        else:
                            st.session_state[f"me_p_def_str_{pid}"] = p_val["default"]
                            
                    if "minimum" in p_val:
                        st.session_state[f"me_p_hmin_{pid}"] = True
                        st.session_state[f"me_p_min_{pid}"] = p_val["minimum"]
                    else:
                        st.session_state[f"me_p_hmin_{pid}"] = False
                        
                    if "maximum" in p_val:
                        st.session_state[f"me_p_hmax_{pid}"] = True
                        st.session_state[f"me_p_max_{pid}"] = p_val["maximum"]
                    else:
                        st.session_state[f"me_p_hmax_{pid}"] = False
                        
                    st.session_state[f"me_p_null_{pid}"] = is_nullable
                    
                st.session_state["me_params"] = me_params
                st.session_state["me_counter"] = counter

            st.selectbox(
                "Seleccionar modelo para editar",
                options=[0] + [m["id_mdl"] for m in modelos_edit],
                format_func=lambda x: "--- Selecciona un modelo ---" if x == 0 else f"[{x}] {modelos_dict[x]['name_mdl']}",
                key="me_selector_ui",
                on_change=on_model_select
            )
            
            if st.session_state.get("me_active"):
                st.space("small")
                
                # METADATOS
                with st.container(border=True):
                    st.markdown("**Metadatos del Modelo**")
                    name_mdl = st.text_input("Nombre del Modelo", placeholder="ej. BTM", key="me_name")
                    desc_mdl = st.text_area("Descripción", placeholder="Explica para qué sirve...", key="me_desc", height=100)
                    trainable_mdl = st.checkbox("Entrenable", key="me_trainable")
                
                    # FORM BUILDER CALLBACKS
                    def edit_add_param_callback():
                        pid = st.session_state["me_counter"]
                        st.session_state["me_counter"] += 1
                        st.session_state[f"me_p_key_{pid}"] = ""
                        st.session_state[f"me_p_title_{pid}"] = ""
                        st.session_state[f"me_p_type_{pid}"] = "Int"
                        st.session_state[f"me_p_desc_{pid}"] = ""
                        st.session_state[f"me_p_hdef_{pid}"] = False
                        st.session_state[f"me_p_hmin_{pid}"] = False
                        st.session_state[f"me_p_hmax_{pid}"] = False
                        st.session_state[f"me_p_null_{pid}"] = False
                        st.session_state["me_params"].append({"id": pid})

                    def edit_del_param_callback(index, pid):
                        for k in list(st.session_state.keys()):
                            if k.startswith(f"me_p_") and k.endswith(f"_{pid}"):
                                del st.session_state[k]
                        st.session_state["me_params"].pop(index)
                        
                    # FORM BUILDER
                    st.markdown("**Configuración de Hiperparámetros**")
                    st.button("Agregar parámetro", icon=":material/add:", on_click=edit_add_param_callback, key="btn_me_add_param")
                    
                    for i, param in enumerate(st.session_state.get("me_params", [])):
                        pid = param["id"]
                        
                        current_title = st.session_state.get(f"me_p_title_{pid}", "")
                        current_type_ui = st.session_state.get(f"me_p_type_{pid}", "Int")
                        expander_title = f"Parámetro: {current_title if current_title else 'Nuevo'} ({current_type_ui})"
                        
                        with st.expander(expander_title, expanded=False):
                            c1, c2, c3 = st.columns([2, 2, 1])
                            
                            c1.text_input("Identificador (Clave del JSON) *", key=f"me_p_key_{pid}", placeholder="ej. alpha")
                            c2.text_input("Título Amigable", key=f"me_p_title_{pid}", placeholder="ej. Alpha (Prior)")
                            
                            opciones_ui = {"Int": "integer", "Float": "number", "String": "string", "Bool": "boolean"}
                            c3.selectbox("Tipo de dato", options=list(opciones_ui.keys()), key=f"me_p_type_{pid}")
                            st.text_input("Descripción / Ayuda", key=f"me_p_desc_{pid}")
                            
                            st.markdown("*Opciones específicas:*")
                            tipo_actual = opciones_ui[st.session_state[f"me_p_type_{pid}"]]
                            
                            row_null = st.columns([1, 1])
                            with row_null[0]:
                                st.checkbox("Puede ser nulo (Opcional)", key=f"me_p_null_{pid}")
                            
                            row_def = st.columns([1, 1])
                            with row_def[0]:
                                has_def = st.checkbox("Tiene valor por defecto", key=f"me_p_hdef_{pid}")
                            with row_def[1]:
                                if has_def:
                                    if tipo_actual in ["integer", "number"]:
                                        step_val = 1 if tipo_actual == "integer" else 0.1
                                        format_val = None if tipo_actual == "integer" else "%g"
                                        st.number_input("Valor", step=step_val, format=format_val, key=f"me_p_def_{pid}", label_visibility="collapsed")
                                    elif tipo_actual == "boolean":
                                        t_col1, t_col2 = st.columns([1, 8], vertical_alignment="center")
                                        with t_col1:
                                            st.toggle("Valor", key=f"me_p_def_bool_{pid}", label_visibility="collapsed")
                                        with t_col2:
                                            estado_actual = st.session_state.get(f"me_p_def_bool_{pid}", False)
                                            st.markdown(f"*{'True' if estado_actual else 'False'}*")
                                    else:
                                        st.text_input("Valor", key=f"me_p_def_str_{pid}", label_visibility="collapsed")
                                        
                            # Fila 3: Mínimo (solo numéricos)
                            if tipo_actual in ["integer", "number"]:
                                row_min = st.columns([1, 1])
                                with row_min[0]:
                                    has_min = st.checkbox("Tiene mínimo", key=f"me_p_hmin_{pid}")
                                with row_min[1]:
                                    if has_min:
                                        step_val = 1 if tipo_actual == "integer" else 0.1
                                        format_val = None if tipo_actual == "integer" else "%g"
                                        st.number_input("Mínimo", step=step_val, format=format_val, key=f"me_p_min_{pid}", label_visibility="collapsed")
                                        
                            # Fila 4: Máximo (solo numéricos)
                            if tipo_actual in ["integer", "number"]:
                                row_max = st.columns([1, 1])
                                with row_max[0]:
                                    has_max = st.checkbox("Tiene máximo", key=f"me_p_hmax_{pid}")
                                with row_max[1]:
                                    if has_max:
                                        step_val = 1 if tipo_actual == "integer" else 0.1
                                        format_val = None if tipo_actual == "integer" else "%g"
                                        st.number_input("Máximo", step=step_val, format=format_val, key=f"me_p_max_{pid}", label_visibility="collapsed")

                            st.button("Eliminar parámetro", icon=":material/delete:", on_click=edit_del_param_callback, args=(i, pid), key=f"me_btn_del_{pid}")

                # RECONSTRUCT JSON
                import json
                import difflib
                
                me_current_state_dict = {
                    k: v for k, v in st.session_state.items()
                    if k.startswith("me_p_") or k in ["me_name", "me_desc", "me_trainable"]
                }
                me_current_signature = json.dumps(me_current_state_dict, sort_keys=True)
                
                if st.session_state.get("me_last_signature") != me_current_signature:
                    st.session_state["me_json_ready"] = False
                    
                st.space("small")
                
                col_gen, col_del = st.columns([1, 1])
                
                with col_gen:
                    gen_clicked = st.button("Generar nuevo JSON", icon=":material/data_object:", key="btn_me_gen_json", width="stretch")
                    
                with col_del:
                    with st.popover("Eliminar modelo", icon=":material/delete:", help="Pide confirmación", width="stretch"):
                        st.error("¿Estás seguro de que deseas eliminar este modelo? Si está siendo usado por alguna instancia, la base de datos rechazará la operación.", icon=":material/warning:")
                        if st.button("Sí, Eliminar Definitivamente", type="primary"):
                            mdl_id = st.session_state.get("me_loaded_id")
                            with st.spinner("Eliminando..."):
                                datos, error = fetch(f"/models/{mdl_id}", method="DELETE")
                            if error:
                                st.error(f"No se pudo eliminar: {error}")
                            else:
                                guardar_toast("Modelo eliminado.", icon=":material/check_circle:")
                                st.session_state["me_clear_form"] = True
                                st.rerun()
                
                if gen_clicked:
                    schema = {"type": "object", "properties": {}, "required": []}
                    is_valid = True
                    
                    for p in st.session_state["me_params"]:
                        pid = p["id"]
                        p_key = st.session_state.get(f"me_p_key_{pid}", "").strip()
                        if not p_key:
                            st.error("Existe un parametro sin identificador.")
                            is_valid = False
                            break
                        p_title = st.session_state.get(f"me_p_title_{pid}", "").strip()
                        if not p_title:
                            st.error(f"El parámetro '{p_key}' no tiene título.")
                            is_valid = False
                            break
                            
                        p_type = opciones_ui[st.session_state[f"me_p_type_{pid}"]]
                        prop = {"title": p_title}

                        # Conservar los campos que el formulario no maneja (ej. enum) si el tipo base no cambió
                        orig_key = st.session_state.get(f"me_p_orig_{pid}")
                        orig_props = st.session_state.get("me_original_json", {}).get("params_mdl", {}).get("properties", {})
                        orig_prop = orig_props.get(orig_key, {}) if orig_key else {}
                        orig_type = orig_prop.get("type", "string")
                        orig_types = [orig_type] if isinstance(orig_type, str) else orig_type
                        if p_type in orig_types:
                            campos_form = {"title", "description", "default", "minimum", "maximum", "type", "nullable"}
                            prop.update({k: v for k, v in orig_prop.items() if k not in campos_form})
                        prop["description"] = st.session_state.get(f"me_p_desc_{pid}", "").strip()
                        
                        if st.session_state.get(f"me_p_hdef_{pid}"):
                            if p_type in ["integer", "number"]:
                                val = st.session_state.get(f"me_p_def_{pid}", 0)
                                prop["default"] = int(val) if p_type == "integer" else float(val)
                            elif p_type == "boolean":
                                prop["default"] = bool(st.session_state.get(f"me_p_def_bool_{pid}", False))
                            elif p_type == "string":
                                prop["default"] = str(st.session_state.get(f"me_p_def_str_{pid}", ""))
                                
                        if p_type in ["integer", "number"] and st.session_state.get(f"me_p_hmin_{pid}"):
                            val_min = st.session_state.get(f"me_p_min_{pid}", 0)
                            prop["minimum"] = int(val_min) if p_type == "integer" else float(val_min)
                            
                        if p_type in ["integer", "number"] and st.session_state.get(f"me_p_hmax_{pid}"):
                            val_max = st.session_state.get(f"me_p_max_{pid}", 0)
                            prop["maximum"] = int(val_max) if p_type == "integer" else float(val_max)
                            
                        is_nullable = st.session_state.get(f"me_p_null_{pid}", False)
                        prop["type"] = [p_type, "null"] if is_nullable else [p_type]
                        prop["nullable"] = is_nullable
                        schema["properties"][p_key] = prop
                        # Un parámetro existente conserva si era obligatorio; uno nuevo es obligatorio si no es nulleable
                        orig_reqs = st.session_state.get("me_original_json", {}).get("params_mdl", {}).get("required", [])
                        es_requerido = (orig_key in orig_reqs) if orig_key else (not is_nullable)
                        if es_requerido:
                            schema["required"].append(p_key)
                            
                    if is_valid:
                        st.session_state["me_json_ready"] = True
                        st.session_state["me_last_signature"] = me_current_signature
                        st.session_state["me_payload"] = {
                            "name_mdl": name_mdl,
                            "desc_mdl": desc_mdl,
                            "trainable_mdl": trainable_mdl,
                            "params_mdl": schema
                        }
                    else:
                        st.session_state["me_json_ready"] = False

                # DIFF MODULE
                if st.session_state.get("me_json_ready", False):
                    st.success("JSON generado exitosamente.")
                    
                    original_schema = st.session_state.get("me_original_json", {})
                    new_schema = st.session_state.get("me_payload", {})
                    
                    orig_str = json.dumps(original_schema, indent=2).splitlines()
                    new_str = json.dumps(new_schema, indent=2).splitlines()
                    
                    diff = list(difflib.unified_diff(orig_str, new_str, fromfile="Original", tofile="Modificado", lineterm=""))
                    
                    with st.expander("Ver diferencias", expanded=True, icon=":material/difference:"):
                        if not diff:
                            st.info("No hay modificaciones en el modelo.")
                        else:
                            st.code("\n".join(diff), language="diff")
                    if st.button("Guardar cambios", icon=":material/save:", width="stretch"):
                        payload = st.session_state.get("me_payload", {})
                        mdl_id = st.session_state.get("me_loaded_id")
                        with st.spinner("Actualizando modelo..."):
                            datos, error = fetch(f"/models/{mdl_id}", method="PATCH", payload=payload)
                        if error:
                            st.error(f"Error al actualizar: {error}")
                        else:
                            guardar_toast("Modelo actualizado.", icon=":material/check_circle:")
                            st.session_state["me_clear_form"] = True
                            st.rerun()