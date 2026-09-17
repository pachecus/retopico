"""
Página: Modelado — Algoritmos e Instancias.

Estructura de la página (2 tabs de primer nivel, con sub-tabs adentro):

- ⚙️ Instancias
    - 📋 Ver:            Listado (tarjetas o tabla) de las instancias ya configuradas 
                         (tabla `model_instance`). Muestra el nombre dado por el usuario, 
                         el algoritmo del que deriva, y permite ver los hiperparámetros 
                         elegidos (`params_mi`). Se muestran los no entrenados primero, 
                         con un botón para generar un Run de entrenamiento.

    - ➕ Crear:          Alta de una nueva instancia. El usuario elige un Modelo
                         de un selectbox, y dinámicamente se le presenta un formulario 
                         generado a partir de los `params_mdl` de dicho algoritmo para 
                         llenar los valores de los hiperparámetros.

    - ✏️ Editar:         Modificar el nombre (`name_mi`) de una instancia existente, 
                         ver/editar sus parámetros o eliminarla (siempre y cuando no esté 
                         asociada ya a un Run en curso/finalizado).

- 🧠 Modelos
    - 📋 Ver:            Catálogo (tarjetas) de los algoritmos soportados 
                         por el sistema (leídos de la tabla `model`). Muestra nombre, 
                         descripción, si es entrenable y un modal/expander con 
                         el esquema de los hiperparámetros que soporta (`params_mdl`).

    - ➕ Crear:          Alta de un nuevo modelo. El usuario crea un Modelo
                          con un nombre, descripción y un esquema de hiperparámetros 
                          (JSON Schema) que luego se usará para generar los formularios 
                          de las instancias.
                          Debe incluir un cartel que indique que es para debug.

    - ✏️ Editar:         Modificar o eliminar un modelo existente, 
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

st.set_page_config(
    page_title="Modelado — uy-social",
    page_icon="🧠",
    layout="wide",
    initial_sidebar_state="expanded",
)

# ── Estilos (Mismo theme oscuro que en Pipelines) ─────────────────────────────
st.markdown(
    """
    <style>
    .stApp { background-color: #0f172a; }
    h1, h2, h3 { color: #f1f5f9 !important; }
    p, label, span { color: #cbd5e1; }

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
    
    /* ── Tarjetas Genéricas ── */
    .generic-card {
        background:#1e293b;
        border:1px solid #334155;
        border-radius:10px;
        padding:.9rem 1.1rem;
        margin-bottom:.6rem;
    }
    .generic-card .nombre { color:#f1f5f9; font-size:1.05rem; font-weight:700; }
    .generic-card .desc { color:#94a3b8; font-size:.85rem; margin:.35rem 0; }
    .generic-card .badge {
        display:inline-block;
        background:#334155;
        color:#86efac;
        border-radius:999px;
        padding:.05rem .6rem;
        font-size:.72rem;
        font-weight:600;
    }
    </style>
    """,
    unsafe_allow_html=True,
)

render_sidebar()

# ── Contenido ─────────────────────────────────────────────────────────────────
st.title("🧠 Modelado — Algoritmos e Instancias")
st.markdown(
    "Definición y configuración de algoritmos de Topic Modeling. Desde aquí puedes "
    "crear nuevas parametrizaciones (Instancias) a partir de los Modelos base soportados."
)
st.divider()

# ── Pestañas Principales ──────────────────────────────────────────────────────
tab_instancias, tab_modelos = st.tabs(["⚙️ Instancias", "🧠 Modelos"])

# ══════════════════════════════════════════════════════════════════════════
# TAB PRINCIPAL: Instancias
# ══════════════════════════════════════════════════════════════════════════
with tab_instancias:
    sub_inst_ver, sub_inst_crear, sub_inst_editar = st.tabs(
        ["📋 Ver", "➕ Crear", "✏️ Editar"]
    )
    
    with sub_inst_ver:
        st.subheader("📋 Instancias Configuradas")
        st.info("(TODO) Mostrar tarjetas/tabla con las instancias. Botón para generar Run de entrenamiento.", icon="🚧")
        
    with sub_inst_crear:
        st.subheader("➕ Crear Instancia")
        
        with st.spinner("Cargando catálogo de modelos..."):
            modelos_inst, error_inst = fetch("/models")
            
        if error_inst:
            st.error(f"Error al cargar modelos: {error_inst}")
        elif not modelos_inst:
            st.info("No hay modelos base registrados para instanciar.", icon="ℹ️")
        else:
            modelos_inst_dict = {m["id_mdl"]: m for m in modelos_inst}
            
            def on_base_model_select():
                sid = st.session_state.get("inst_modelo_selector")
                if sid == 0:
                    st.session_state["inst_active"] = False
                    return
                st.session_state["inst_active"] = True
                st.session_state["inst_loaded_model"] = modelos_inst_dict[sid]

            st.selectbox(
                "Seleccionar Modelo Base",
                options=[0] + [m["id_mdl"] for m in modelos_inst],
                format_func=lambda x: "--- Selecciona un modelo ---" if x == 0 else f"[{x}] {modelos_inst_dict[x]['name_mdl']}",
                key="inst_modelo_selector",
                on_change=on_base_model_select
            )

            if st.session_state.get("inst_active"):
                st.divider()
                st.markdown("**Metadatos de la Instancia**")
                name_mi = st.text_input("Nombre de la Instancia", placeholder="ej. BTM Alpha Alto", key="inst_name")
                
                st.markdown("**Hiperparámetros**")
                
                modelo_seleccionado = st.session_state["inst_loaded_model"]
                params_schema = modelo_seleccionado.get("params_mdl", {})
                props = params_schema.get("properties", {})
                reqs = params_schema.get("required", [])
                
                inst_params_payload = {}
                
                if st.session_state.get("inst_clear_form", False):
                    # Limpiamos todo el estado asociado al formulario
                    st.session_state["inst_name"] = ""
                    for p_key in props.keys():
                        if f"inst_p_{p_key}" in st.session_state:
                            del st.session_state[f"inst_p_{p_key}"]
                    st.session_state["inst_clear_form"] = False
                    st.session_state["inst_active"] = False
                    st.session_state["inst_modelo_selector"] = 0
                    st.rerun()

                if not props:
                    st.info("Este modelo no requiere hiperparámetros.")
                else:
                    for p_key, p_val in props.items():
                        p_type = p_val.get("type", "string")
                        p_title = p_val.get("title", p_key)
                        p_desc = p_val.get("description", "")
                        is_required = p_key in reqs
                        
                        label = f"{p_title} {'*' if is_required else ''}"
                        
                        st_key = f"inst_p_{p_key}"
                        
                        if p_type in ["integer", "number"]:
                            step_val = 1 if p_type == "integer" else 0.1
                            format_val = None if p_type == "integer" else "%g"
                            
                            kwargs = {"step": step_val, "format": format_val, "help": p_desc, "key": st_key}
                            if "minimum" in p_val:
                                kwargs["min_value"] = (int(p_val["minimum"]) if p_type == "integer" else float(p_val["minimum"]))
                            if "maximum" in p_val:
                                kwargs["max_value"] = (int(p_val["maximum"]) if p_type == "integer" else float(p_val["maximum"]))
                                
                            if "default" in p_val and st_key not in st.session_state:
                                kwargs["value"] = (int(p_val["default"]) if p_type == "integer" else float(p_val["default"]))
                            elif st_key not in st.session_state:
                                kwargs["value"] = kwargs.get("min_value", 0 if p_type == "integer" else 0.0)
                                
                            val = st.number_input(label, **kwargs)
                            inst_params_payload[p_key] = val
                            
                        elif p_type == "boolean":
                            if "default" in p_val and st_key not in st.session_state:
                                st.session_state[st_key] = bool(p_val["default"])
                            val = st.toggle(label, help=p_desc, key=st_key)
                            inst_params_payload[p_key] = val
                            
                        else: # string
                            if "default" in p_val and st_key not in st.session_state:
                                st.session_state[st_key] = str(p_val["default"])
                            val = st.text_input(label, help=p_desc, key=st_key)
                            inst_params_payload[p_key] = val

                st.divider()
                
                if st.button("🚀 Crear Instancia", type="primary"):
                    if not name_mi.strip():
                        st.error("El nombre de la instancia es obligatorio.")
                    else:
                        payload = {
                            "id_mdl": modelo_seleccionado["id_mdl"],
                            "name_mi": name_mi,
                            "params_mi": inst_params_payload
                        }
                        with st.spinner("Guardando instancia..."):
                            datos, error = fetch("/model-instances", method="POST", payload=payload)
                        
                        if error:
                            st.error(f"Error al crear la instancia: {error}")
                        else:
                            st.success("✅ Instancia creada exitosamente.")
                            if modelo_seleccionado.get("trainable_mdl"):
                                st.info("💡 Este modelo es entrenable. Puedes generar un Run para entrenarlo desde la sección de Tareas.")
                            # Activamos la limpieza para la próxima interacción
                            st.session_state["inst_clear_form"] = True
        
    with sub_inst_editar:
        st.subheader("✏️ Editar / Borrar Instancia")
        st.info("(TODO) Selector de instancia para editar nombre/parámetros o eliminar.", icon="🚧")

# ══════════════════════════════════════════════════════════════════════════
# TAB PRINCIPAL: Modelos
# ══════════════════════════════════════════════════════════════════════════
with tab_modelos:
    sub_mod_ver, sub_mod_crear, sub_mod_editar = st.tabs(
        ["📋 Ver", "➕ Crear", "✏️ Editar"]
    )
    
    with sub_mod_ver:
        c1, c2 = st.columns([8, 1])
        c1.subheader("📋 Modelos Soportados")
        # El simple hecho de clickear el botón hace que Streamlit recargue el script y vuelva a hacer el fetch
        c2.button("🔄 Recargar", key="btn_reload_models")
        
        with st.spinner("Cargando catálogo de modelos..."):
            modelos, error = fetch("/models")
            
        if error:
            st.error(f"Error al cargar modelos: {error}")
        elif not modelos:
            st.info("No hay modelos base registrados. Ve a la pestaña 'Crear' para agregar uno.", icon="ℹ️")
        else:
            # Mostramos los modelos en orden inverso (más reciente primero)
            for modelo in reversed(modelos):
                with st.container(border=True):
                    # Título y Badge
                    trainable_badge = "Entrenable" if modelo.get("trainable_mdl") else "Pre-entrenado"
                    st.markdown(
                        f"<div style='display:flex; justify-content:space-between; align-items:center'>"
                        f"<h3 style='margin:0'>{modelo['name_mdl']}</h3>"
                        f"<span class='badge'>{trainable_badge}</span>"
                        f"</div>", 
                        unsafe_allow_html=True
                    )
                    
                    # Descripción
                    st.markdown(f"<p class='desc'>{modelo.get('desc_mdl', 'Sin descripción')}</p>", unsafe_allow_html=True)
                    
                    # Expander de hiperparámetros
                    params = modelo.get("params_mdl", {})
                    props = params.get("properties", {})
                    
                    if not props:
                        st.info("Este modelo no requiere hiperparámetros configurables.")
                    else:
                        with st.expander(f"⚙️ Hiperparámetros Configurables ({len(props)})"):
                            for p_key, p_val in props.items():
                                req_tag = "*" if p_key in params.get("required", []) else ""
                                p_type = p_val.get("type", "unknown")
                                p_title = p_val.get("title", p_key)
                                p_desc = p_val.get("description", "")
                                
                                # Extraer info extra (default, min, max)
                                extra_info = []
                                if "default" in p_val:
                                    extra_info.append(f"Default: {p_val['default']}")
                                if "minimum" in p_val:
                                    extra_info.append(f"Min: {p_val['minimum']}")
                                if "maximum" in p_val:
                                    extra_info.append(f"Max: {p_val['maximum']}")
                                
                                extra_str = f" `[{' | '.join(extra_info)}]`" if extra_info else ""
                                
                                st.markdown(f"- **`{p_key}`{req_tag}** *({p_type})*: {p_title} - {p_desc}{extra_str}")
                                
                    st.button(f"➕ Crear Instancia de {modelo['name_mdl']}", key=f"btn_cta_{modelo['id_mdl']}", help="Ir a la pestaña de 'Crear Instancia'")
        
    with sub_mod_crear:
        st.subheader("➕ Crear Modelo Base")
        st.warning("⚠️ **Zona Debug:** Crear un modelo aquí requiere implementación backend para funcionar.", icon="🛠️")
        
        # 1. Limpieza diferida del formulario (flag)
        if st.session_state.get("mb_clear_form", False):
            st.session_state["mb_name"] = ""
            st.session_state["mb_desc"] = ""
            
            keys_to_clear = ["mb_params", "mb_counter", "mb_json_ready", "mb_last_signature", "mb_payload"]
            for k in list(st.session_state.keys()):
                if k in keys_to_clear or k.startswith("mb_p_"):
                    del st.session_state[k]
                    
            st.session_state["mb_params"] = []
            st.session_state["mb_counter"] = 0
            st.session_state["mb_clear_form"] = False

            st.success(f"✅ Modelo guardado con éxito. Ve a la pestaña 'Ver' para revisar el catálogo.")
            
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
            st.button("➕ Agregar Parámetro", on_click=add_param_callback)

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
                    st.button("🗑️ Eliminar Parámetro", key=f"mb_p_del_{pid}", on_click=del_param_callback, args=(i, pid))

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

        st.divider()
        
        # 4. Compilación y Guardado
        col_btn1, col_btn2 = st.columns([1, 4])
        with col_btn1:
            gen_clicked = st.button("💾 Generar JSON", type="primary")
            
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
                    prop = {"type": p_type}
                    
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
        if btn_guardar_ph.button("🚀 Guardar Modelo", disabled=not st.session_state.get("mb_json_ready", False)):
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
        st.subheader("✏️ Editar / Borrar Modelo Base")
        
        # 1. Limpieza diferida (flag) tras guardar o borrar exitosamente
        if st.session_state.get("me_clear_form", False):
            if "me_selector_ui" in st.session_state:
                st.session_state["me_selector_ui"] = 0
            st.session_state["me_active"] = False
            
            keys_to_delete = ["me_name", "me_desc", "me_trainable", "me_loaded_id", "me_original_json", "me_payload", "me_json_ready", "me_params", "me_counter", "me_last_signature"]
            for k in list(st.session_state.keys()):
                if k.startswith("me_p_") or k in keys_to_delete:
                    del st.session_state[k]
                    
            st.session_state["me_clear_form"] = False
            
        st.warning("⚠️ **Zona Debug:** Editar modelos puede romper instancias existentes si se altera el schema.", icon="🛠️")
        with st.spinner("Cargando catálogo..."):
            modelos_edit, error_edit = fetch("/models")
            
        if error_edit:
            st.error(error_edit)
        elif not modelos_edit:
            st.info("No hay modelos registrados para editar.", icon="ℹ️")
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
                    st.session_state[f"me_p_title_{pid}"] = p_val.get("title", p_key)
                    st.session_state[f"me_p_desc_{pid}"] = p_val.get("description", "")
                    
                    p_type = p_val.get("type", "string")
                    # Mapeo inverso de JSON Schema al Form Builder
                    if p_type == "integer": type_ui = "Int"
                    elif p_type == "number": type_ui = "Float"
                    elif p_type == "boolean": type_ui = "Bool"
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
                        
                    st.session_state[f"me_p_null_{pid}"] = (p_key not in reqs)
                    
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
                st.divider()
                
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
                    st.button("➕ Agregar Parámetro", on_click=edit_add_param_callback, key="btn_me_add_param")
                    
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

                            st.button("🗑️ Eliminar Parámetro", on_click=edit_del_param_callback, args=(i, pid), key=f"me_btn_del_{pid}")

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
                    
                st.divider()
                
                col_gen, col_del = st.columns([1, 1])
                
                with col_gen:
                    gen_clicked = st.button("🔨 Generar nuevo JSON", key="btn_me_gen_json", use_container_width=True)
                    
                with col_del:
                    with st.popover("🗑️ Eliminar Modelo", help="Haz clic para confirmar", use_container_width=True):
                        st.error("¿Estás seguro de que deseas eliminar este modelo? Si está siendo usado por alguna instancia, la base de datos rechazará la operación.", icon="⚠️")
                        if st.button("Sí, Eliminar Definitivamente", type="primary"):
                            mdl_id = st.session_state.get("me_loaded_id")
                            with st.spinner("Eliminando..."):
                                datos, error = fetch(f"/models/{mdl_id}", method="DELETE")
                            if error:
                                st.error(f"No se pudo eliminar: {error}")
                            else:
                                st.toast("✅ Modelo eliminado correctamente.")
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
                        prop = {"type": p_type, "title": p_title}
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
                        prop["nullable"] = is_nullable
                        schema["properties"][p_key] = prop
                        if not is_nullable:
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
                    
                    with st.expander("🔍 Ver diferencias (Diff)", expanded=True):
                        if not diff:
                            st.info("No hay modificaciones en el modelo.")
                        else:
                            st.code("\n".join(diff), language="diff")
                    if st.button("💾 Guardar Cambios", use_container_width=True):
                        payload = st.session_state.get("me_payload", {})
                        mdl_id = st.session_state.get("me_loaded_id")
                        with st.spinner("Actualizando modelo..."):
                            datos, error = fetch(f"/models/{mdl_id}", method="PATCH", payload=payload)
                        if error:
                            st.error(f"Error al actualizar: {error}")
                        else:
                            st.toast("✅ Modelo actualizado con éxito.")
                            st.session_state["me_clear_form"] = True
                            st.rerun()