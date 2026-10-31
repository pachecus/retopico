"""
Página: Preprocesamiento — Pipelines y Módulos.

Estructura de la página (2 tabs de primer nivel, con sub-tabs adentro):

- Pipelines
    - Ver:     tarjetas con los pipelines disponibles y diagrama de flujo
               detallado de la secuencia (name_p, version_p) ordenada por
               order_ps.
    - Sandbox: comparar mensajes antes/después de un pipeline ya ejecutado
               (`messages.message_m` vs `message_versions.clean_message_mv`).
    - Crear:   alta de un pipeline nuevo (name_pp, desc_pp) y su secuencia
               inicial de pasos.
    - Editar:  modificar name_pp/desc_pp de un pipeline existente,
               reordenar/agregar/quitar pasos de su secuencia, y borrarlo.

- Módulos
    - Tarjetas: catálogo en tarjetas, con modal de parámetros.
    - Tabla:    catálogo en tabla, con selector + modal de parámetros.
    - Crear:    alta de un módulo nuevo (name_p, version_p, desc_p,
                params_p en JSON).
    - Editar:   edición y borrado de un módulo existente.

Los datos se leen y escriben a través de la API REST (`/preprocessing/*`,
`/mensajes/*`, `/social-media`).
"""

import json
import os
import sys

import pandas as pd
import requests
import streamlit as st

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from components.sidebar import render_sidebar
from components.ui import metric_card, param_chips

API_BASE = os.getenv("API_BASE_URL", "http://api:8404")

st.set_page_config(
    page_title="Pipelines · ReTópico",
    page_icon="static/retopico_icono.svg",
    layout="wide",
    initial_sidebar_state="expanded",
)

render_sidebar()


# ══════════════════════════════════════════════════════════════════════════
# Helpers de red
# ══════════════════════════════════════════════════════════════════════════
def api(method: str, endpoint: str, timeout: int = 15, **kwargs):
    """
    Llamada genérica a la API (GET/POST/PATCH/PUT/DELETE).
    Devuelve (data, error_msg). En 2xx sin body, data queda como {}.
    """
    try:
        r = requests.request(method, f"{API_BASE}{endpoint}", timeout=timeout, **kwargs)
        r.raise_for_status()
        try:
            return r.json(), None
        except ValueError:
            return {}, None
    except requests.exceptions.ConnectionError:
        return None, f"No se puede conectar a la API en `{API_BASE}`."
    except requests.exceptions.Timeout:
        return None, f"La API tardó más de {timeout}s en responder (timeout)."
    except requests.exceptions.HTTPError as e:
        try:
            detalle = e.response.json().get("detail", e.response.text)
        except Exception:
            detalle = e.response.text
        return None, f"Error {e.response.status_code}: {detalle}"
    except requests.exceptions.RequestException as e:
        return None, f"Error de red al consultar la API: {e}"


def fetch(endpoint: str, params: dict | None = None, timeout: int = 15):
    """GET a la API. Devuelve (data, error_msg)."""
    return api("GET", endpoint, timeout=timeout, params=params)


# ══════════════════════════════════════════════════════════════════════════
# Helpers de renderizado — Pipelines
# ══════════════════════════════════════════════════════════════════════════
def render_flujo(pasos: list[dict], lugar: str):
    """Diagrama de flujo: un nodo por paso, ordenado por order_ps, con flechas
    entre pasos consecutivos. Los nodos se acomodan en varias líneas si no
    entran en una: hay pipelines de once pasos. `lugar` distingue las keys: las
    pestañas se dibujan todas en la misma corrida, y el diagrama está en dos."""
    # Las tarjetas entran en orden y una luz las recorre (ver _FLUJO_CSS en
    # components/ui.py); las keys llevan el índice primero.
    with st.container(horizontal=True, gap="small", vertical_alignment="center"):
        for i, paso in enumerate(pasos):
            with st.container(border=True, width="content", key=f"tarjeta_paso{i}_{lugar}"):
                st.markdown(f":orange-badge[{paso['order_ps']}] **{paso['name_p']}**  \n"
                            f":gray[v{paso['version_p']}]")
            if i < len(pasos) - 1:
                st.container(key=f"flecha{i}_{lugar}", width="content").markdown(
                    ":orange[:material/arrow_forward:]")


def selector_secuencia(modulos: list[dict], pasos_iniciales: list[dict], key_prefix: str):
    """
    UI reusable para armar/editar la secuencia de un pipeline: multiselect
    para elegir qué módulos entran, más una tabla editable para fijar el
    orden. Devuelve la lista final de id_p en el orden elegido.

    `pasos_iniciales` (opcional) trae la secuencia actual, con forma
    [{"id_p":.., "name_p":.., "version_p":.., "order_ps":..}, ...].
    """
    if not modulos:
        st.warning(
            "Todavía no hay módulos en el catálogo. Creá al menos uno en la "
            "pestaña **Módulos → Crear** antes de armar un pipeline.",
            icon=":material/warning:",
        )
        return []

    opciones = {f"{m['name_p']} (v{m['version_p']}) · id {m['id_p']}": m["id_p"] for m in modulos}
    id_a_label = {v: k for k, v in opciones.items()}

    default_labels = [
        id_a_label[p["id_p"]] for p in sorted(pasos_iniciales, key=lambda p: p["order_ps"])
        if p["id_p"] in id_a_label
    ]

    elegidos_labels = st.multiselect(
        "Módulos incluidos",
        options=list(opciones.keys()),
        default=default_labels,
        key=f"{key_prefix}_multiselect",
        help="Elegí los módulos que va a tener el pipeline. El orden se define abajo.",
    )

    if not elegidos_labels:
        st.info("Elegí al menos un módulo para definir la secuencia.", icon=":material/route:")
        return []

    # Tabla editable de orden: se pre-llena respetando el orden anterior
    # cuando corresponde, y agrega al final los módulos recién elegidos.
    orden_previo = {p["id_p"]: p["order_ps"] for p in pasos_iniciales}
    filas = []
    for i, label in enumerate(elegidos_labels):
        id_p = opciones[label]
        filas.append({
            "orden": orden_previo.get(id_p, 100 + i),
            "id_p": id_p,
            "módulo": label,
        })
    filas.sort(key=lambda f: f["orden"])
    for i, f in enumerate(filas, start=1):
        f["orden"] = i

    editado = st.data_editor(
        filas,
        column_config={
            "orden": st.column_config.NumberColumn("Orden", min_value=1, step=1, width="small"),
            "id_p": None,  # oculto, solo interno
            "módulo": st.column_config.TextColumn("Módulo", disabled=True),
        },
        hide_index=True,
        width="stretch",
        key=f"{key_prefix}_orden_editor",
    )

    secuencia_final = [f["id_p"] for f in sorted(editado, key=lambda f: f["orden"])]
    return secuencia_final


# ══════════════════════════════════════════════════════════════════════════
# Helpers de renderizado — Sandbox
# ══════════════════════════════════════════════════════════════════════════
def cargar_redes_sociales():
    data, err = fetch("/social-media")
    if err or not data:
        return []
    return data


# ══════════════════════════════════════════════════════════════════════════
# Helpers de renderizado — Módulos (catálogo + parámetros)
# ══════════════════════════════════════════════════════════════════════════
def _render_params(params: dict | list | None):
    """Renderiza `params_p` como árbol JSON navegable y, si es un dict plano
    (o casi plano), también como tabla clave-valor más fácil de leer."""
    if params is None:
        st.info("Este módulo no tiene parámetros registrados.", icon=":material/info:")
        return

    # Primero las fichas (lo que se lee de un vistazo), después el JSON entero.
    if isinstance(params, dict) and params:
        param_chips({k: v if not isinstance(v, (dict, list)) else f"{type(v).__name__} ({len(v)})"
                     for k, v in params.items()}, color="orange")
        st.space("small")
    st.json(params, expanded=True)


# Compatibilidad: st.dialog es relativamente nuevo (Streamlit >= 1.31). Si no
# existe en la versión instalada, caemos a un expander en la misma página.
_tiene_dialog = hasattr(st, "dialog")

if _tiene_dialog:

    @st.dialog("Parámetros del módulo", width="large")
    def _mostrar_dialogo_params(modulo: dict):
        st.markdown(f"### {modulo['name_p']} :orange-badge[v{modulo['version_p']}]")
        if modulo.get("desc_p"):
            st.caption(modulo["desc_p"])
        _render_params(modulo.get("params_p"))


# ── Contenido ─────────────────────────────────────────────────────────────────
st.title("Pipelines")
st.caption(
    "Un pipeline es una secuencia ordenada de módulos de preprocesamiento "
    "(tokenizar, quitar stopwords, normalizar…). Acá se ven, crean, editan y "
    "prueban, y se administra el catálogo de módulos."
)

tab_pipelines, tab_modulos = st.tabs(["Pipelines", "Módulos"])

# ══════════════════════════════════════════════════════════════════════════
# TAB PRINCIPAL: Pipelines
# ══════════════════════════════════════════════════════════════════════════
with tab_pipelines:
    tab_ver, tab_sandbox, tab_crear, tab_editar = st.tabs(
        ["Ver", "Sandbox", "Crear", "Editar"]
    )

    # ── Sub-tab: Ver ─────────────────────────────────────────────────────
    with tab_ver:
        with st.spinner("Cargando pipelines…"):
            pipelines, err = fetch("/preprocessing/pipelines")

        if err:
            st.error(err)
        elif not pipelines:
            st.info("Todavía no hay pipelines registrados. Creá uno en la pestaña **Crear**.",
                    icon=":material/inbox:")
        else:
            cols = st.columns(3)
            for i, p in enumerate(pipelines):
                # `tarjeta_`: entra y se levanta como las demás (ver MOVIMIENTO_CSS).
                with cols[i % 3].container(border=True, height="stretch", key=f"tarjeta_pp_{p['id_pp']}"):
                    st.markdown(f"**{p['name_pp']}**")
                    st.caption(p.get("desc_pp") or "Sin descripción.")
                    st.markdown(f":orange-badge[:material/route: {p['steps_count']} paso(s)]")

            st.space("small")
            st.subheader(":orange[:material/route:] Diagrama de flujo")

            nombres = {p["name_pp"]: p["id_pp"] for p in pipelines}
            seleccion = st.selectbox("Pipeline a visualizar", list(nombres.keys()), key="ver_select")
            id_pp = nombres[seleccion]

            with st.spinner("Cargando detalle del pipeline…"):
                detalle, err_det = fetch(f"/preprocessing/pipelines/{id_pp}")

            if err_det:
                st.error(err_det)
            else:
                if detalle.get("desc_pp"):
                    st.caption(detalle["desc_pp"])
                pasos = detalle["pasos"]
                if not pasos:
                    st.info("Este pipeline todavía no tiene pasos configurados.", icon=":material/route:")
                else:
                    render_flujo(pasos, "ver")
                    st.space("small")
                    st.markdown("**Parámetros por paso**")
                    st.caption("Expandí cada paso para ver los parámetros del módulo correspondiente.")
                    for paso in pasos:
                        with st.expander(f"Paso {paso['order_ps']} · {paso['name_p']} (v{paso['version_p']})",
                                         icon=":material/tune:"):
                            _render_params(paso.get("params_p"))

    # ── Sub-tab: Sandbox ─────────────────────────────────────────────────
    with tab_sandbox:
        st.subheader(":orange[:material/compare:] Comparador de mensajes")
        st.caption(
            "Elegí un pipeline ya ejecutado y mirá lado a lado el mensaje "
            "original y el resultado limpio, con los pasos que atravesó en el medio."
        )

        with st.spinner("Cargando pipelines…"):
            pipelines_sb, err_pp_sb = fetch("/preprocessing/pipelines")
        redes_sociales_sb = cargar_redes_sociales()

        if err_pp_sb:
            st.error(err_pp_sb)
        elif not pipelines_sb:
            st.info("Todavía no hay pipelines registrados.", icon=":material/inbox:")
        else:
            col_f1, col_f2, col_f3 = st.columns([1.3, 1, 1])

            with col_f1:
                nombres_pp_sb = {f"{p['name_pp']} ({p['steps_count']} pasos)": p["id_pp"] for p in pipelines_sb}
                seleccion_pp_sb = st.selectbox("Pipeline", list(nombres_pp_sb.keys()), key="sandbox_pipeline_select")
                id_pp_sb = nombres_pp_sb[seleccion_pp_sb]

            with col_f2:
                # Vacías: sin filtro de fechas. (Con el último año por defecto el
                # comparador arrancaba vacío si lo procesado era más viejo.)
                col_desde, col_hasta = st.columns(2)
                fecha_inicio = col_desde.date_input("Desde", value=None, key="sandbox_desde",
                                                    help="Filtra por la fecha del mensaje original.")
                fecha_fin = col_hasta.date_input("Hasta", value=None, key="sandbox_hasta")

            with col_f3:
                if redes_sociales_sb:
                    opciones_sm = ["Todas"] + [rs["name_sm"] for rs in redes_sociales_sb]
                    red_social_sel = st.selectbox("Red social (opcional)", opciones_sm, key="sandbox_red_social")
                else:
                    red_social_sel = "Todas"

            id_sm = None
            if red_social_sel != "Todas" and redes_sociales_sb:
                id_sm = next((rs["id_sm"] for rs in redes_sociales_sb if rs["name_sm"] == red_social_sel), None)

            # Detalle del pipeline elegido (para la pista central de pasos)
            with st.spinner("Cargando pasos del pipeline…"):
                detalle_pp_sb, err_detalle_sb = fetch(f"/preprocessing/pipelines/{id_pp_sb}")

            if err_detalle_sb:
                st.error(err_detalle_sb)
            else:
                pasos_pipeline_sb = detalle_pp_sb["pasos"]

                if fecha_inicio and fecha_fin and fecha_inicio > fecha_fin:
                    st.error("La fecha de inicio no puede ser posterior a la fecha de fin.")
                else:
                    params_conteo = {"id_pp": id_pp_sb}
                    if fecha_inicio:
                        params_conteo["fecha_inicio"] = fecha_inicio.isoformat()
                    if fecha_fin:
                        params_conteo["fecha_fin"] = fecha_fin.isoformat()
                    if id_sm is not None:
                        params_conteo["id_sm"] = id_sm

                    with st.spinner("Calculando mensajes procesados disponibles…", show_time=True):
                        conteo, err_conteo = fetch("/preprocessing/sandbox/conteo", params=params_conteo, timeout=30)

                    if err_conteo:
                        st.warning(f"No se pudo calcular cuántos mensajes hay disponibles: {err_conteo}")
                        cantidad_disponible = None
                    else:
                        cantidad_disponible = conteo["cantidad"]
                        if cantidad_disponible == 0:
                            st.info(
                                "Este pipeline todavía no tiene mensajes procesados que cumplan el filtro "
                                "(no hay filas en `message_versions` para este `id_pp`). Probá con otro "
                                "pipeline, otra red social o un rango de fechas más amplio.",
                                icon=":material/search_off:",
                            )
                        else:
                            st.markdown(f":orange-badge[:material/forum: {cantidad_disponible:,} mensajes procesados] "
                                        ":gray[disponibles con ese filtro]".replace(",", "."))

                    with st.form("form_sandbox"):
                        tope = min(30, cantidad_disponible) if cantidad_disponible else 30
                        tope = max(tope, 3)
                        valor_default = min(5, tope)

                        cantidad = st.slider("Cantidad a comparar", min_value=1, max_value=tope, value=valor_default)
                        submitted = st.form_submit_button(
                            "Muestrear y comparar", icon=":material/casino:", type="primary",
                            width="stretch",
                            disabled=bool(cantidad_disponible == 0 or cantidad_disponible is None),
                        )

                    if submitted:
                        params = dict(params_conteo)
                        params["cantidad"] = cantidad
                        with st.spinner("Muestreando mensajes…", show_time=True):
                            resultados, err = fetch("/preprocessing/sandbox/muestreo", params=params, timeout=45)

                        if err:
                            st.error(err)
                        elif not resultados:
                            st.info("No se encontraron mensajes procesados que cumplan ese filtro.",
                                    icon=":material/search_off:")
                        else:
                            st.session_state["sandbox_resultados"] = resultados
                            st.session_state["sandbox_pasos"] = pasos_pipeline_sb
                            st.session_state["sandbox_pipeline_nombre"] = detalle_pp_sb["name_pp"]

                    resultados = st.session_state.get("sandbox_resultados")
                    if resultados:
                        st.space("small")
                        st.subheader(f":orange[:material/compare_arrows:] Comparación · "
                                     f"{st.session_state.get('sandbox_pipeline_nombre', '')}")

                        pasos_guardados = st.session_state.get("sandbox_pasos", [])
                        # Los pasos, una vez arriba: son los mismos para todos los mensajes.
                        if pasos_guardados:
                            render_flujo(pasos_guardados, "sandbox")
                            st.space("small")

                        for n, m in enumerate(resultados):
                            # Cada mensaje en su tarjeta: el original a la izquierda y el
                            # texto limpio a la derecha. Los textos van con st.text: son
                            # de la gente y no se interpretan.
                            with st.container(border=True, key=f"tarjeta_sb_{n}_{m['id_m']}"):
                                fecha = str(m["fecha"]).replace("T", " ")[:16]
                                procesado = str(m["fecha_procesado"]).replace("T", " ")[:16]
                                st.caption(f"#{m['id_m']} · {m['red_social']} › {m['foro']} › {m['thread']} · "
                                           f"{fecha} · procesado {procesado}")
                                col_antes, col_centro, col_despues = st.columns(
                                    [5, 1, 5], vertical_alignment="center")
                                with col_antes:
                                    st.markdown(":gray-badge[Antes]")
                                    st.text(str(m["mensaje_original"]))
                                with col_centro:
                                    st.markdown(f":orange[:material/arrow_forward:]  \n"
                                                f":gray[{len(pasos_guardados)} pasos]", text_alignment="center")
                                with col_despues:
                                    # Cuánto se sacó: las palabras de antes y las que quedaron.
                                    antes_n = len(str(m["mensaje_original"]).split())
                                    despues_n = len(str(m.get("mensaje_limpio") or "").split())
                                    st.markdown(f":orange-badge[Después] "
                                                f":gray-badge[{antes_n} → {despues_n} palabras]")
                                    if m.get("mensaje_limpio"):
                                        st.text(str(m["mensaje_limpio"]))
                                    else:
                                        st.caption("Sin texto limpio registrado.")

                        df_sb = pd.DataFrame(resultados)
                        csv = df_sb.to_csv(index=False).encode("utf-8")
                        st.download_button(
                            "Descargar comparación (CSV)", icon=":material/download:",
                            data=csv,
                            file_name="sandbox_comparacion_mensajes.csv",
                            mime="text/csv",
                            key="sandbox_download_csv",
                        )

    # ── Sub-tab: Crear ───────────────────────────────────────────────────
    with tab_crear:
        st.subheader(":orange[:material/add:] Nuevo pipeline")

        modulos_crear, err_mod = fetch("/preprocessing/modules")
        if err_mod:
            st.error(err_mod)
            modulos_crear = []

        with st.form("form_crear_pipeline", clear_on_submit=False):
            name_pp = st.text_input("Nombre del pipeline *", placeholder="p. ej. limpieza_basica_v1")
            desc_pp = st.text_area("Descripción", placeholder="Qué hace este pipeline, para qué se usa...")
            st.markdown("**Secuencia de pasos**")
            secuencia = selector_secuencia(modulos_crear, [], key_prefix="crear")
            submit_crear = st.form_submit_button("Crear pipeline", icon=":material/add:", type="primary")

        if submit_crear:
            if not name_pp.strip():
                st.error("El nombre del pipeline es obligatorio.")
            else:
                data, err_crear = api(
                    "POST",
                    "/preprocessing/pipelines",
                    json={"name_pp": name_pp.strip(), "desc_pp": desc_pp.strip() or None},
                )
                if err_crear:
                    st.error(err_crear)
                else:
                    id_pp_nuevo = data["id_pp"]
                    if secuencia:
                        _, err_seq = api(
                            "PUT",
                            f"/preprocessing/pipelines/{id_pp_nuevo}/sequence",
                            json={"secuencia": secuencia},
                        )
                        if err_seq:
                            st.warning(
                                f"El pipeline se creó (id {id_pp_nuevo}) pero falló al cargar la secuencia: {err_seq}"
                            )
                            st.stop()
                    st.success(f"Pipeline **{name_pp}** creado (id {id_pp_nuevo}).", icon=":material/check_circle:")
                    st.cache_data.clear()

    # ── Sub-tab: Editar ──────────────────────────────────────────────────
    with tab_editar:
        st.subheader(":orange[:material/edit:] Editar un pipeline")
        st.warning("**Zona debug:** editar pipelines puede afectar preprocesamientos ya hechos. Usar con cuidado.",
                   icon=":material/build:")

        pipelines_editar, err_pe = fetch("/preprocessing/pipelines")
        if err_pe:
            st.error(err_pe)
            pipelines_editar = []

        if not pipelines_editar:
            st.info("Todavía no hay pipelines para editar.", icon=":material/inbox:")
        else:
            nombres_e = {p["name_pp"]: p["id_pp"] for p in pipelines_editar}
            seleccion_e = st.selectbox("Pipeline a editar", list(nombres_e.keys()), key="editar_select")
            id_pp_e = nombres_e[seleccion_e]

            detalle_e, err_det_e = fetch(f"/preprocessing/pipelines/{id_pp_e}")
            modulos_e, err_mod_e = fetch("/preprocessing/modules")

            if err_det_e:
                st.error(err_det_e)
            elif err_mod_e:
                st.error(err_mod_e)
            else:
                with st.form("form_editar_pipeline"):
                    name_pp_e = st.text_input("Nombre *", value=detalle_e["name_pp"])
                    desc_pp_e = st.text_area("Descripción", value=detalle_e.get("desc_pp") or "")
                    st.markdown("**Secuencia de pasos**")
                    secuencia_e = selector_secuencia(modulos_e, detalle_e["pasos"], key_prefix=f"editar_{id_pp_e}")
                    guardar = st.form_submit_button("Guardar cambios", icon=":material/save:", type="primary")

                if guardar:
                    if not name_pp_e.strip():
                        st.error("El nombre del pipeline es obligatorio.")
                    else:
                        _, err_upd = api(
                            "PATCH",
                            f"/preprocessing/pipelines/{id_pp_e}",
                            json={"name_pp": name_pp_e.strip(), "desc_pp": desc_pp_e.strip() or None},
                        )
                        _, err_seq = api(
                            "PUT",
                            f"/preprocessing/pipelines/{id_pp_e}/sequence",
                            json={"secuencia": secuencia_e},
                        )
                        if err_upd or err_seq:
                            st.error(err_upd or err_seq)
                        else:
                            st.success("Pipeline actualizado.", icon=":material/check_circle:")
                            st.cache_data.clear()

                st.space("small")
                st.markdown(":red[:material/warning:] **Zona de riesgo**")
                confirmar = st.checkbox(f"Confirmo que quiero borrar el pipeline «{seleccion_e}»", key=f"conf_del_{id_pp_e}")
                if st.button("Borrar pipeline", icon=":material/delete:", disabled=not confirmar,
                             key=f"btn_del_{id_pp_e}"):
                    _, err_del = api("DELETE", f"/preprocessing/pipelines/{id_pp_e}")
                    if err_del:
                        st.error(err_del)
                    else:
                        st.success(f"Pipeline «{seleccion_e}» eliminado.")
                        st.cache_data.clear()
                        st.rerun()

# ══════════════════════════════════════════════════════════════════════════
# TAB PRINCIPAL: Módulos
# ══════════════════════════════════════════════════════════════════════════
with tab_modulos:
    sub_ver, sub_ver_tabla, sub_crear, sub_editar = st.tabs(
        ["Tarjetas", "Tabla", "Crear", "Editar"]
    )

    # ── Sub-tab: Ver (tarjetas) ──────────────────────────────────────────
    with sub_ver:
        with st.spinner("Cargando módulos…"):
            modulos_mod, err_mod_top = fetch("/preprocessing/modules")

        if err_mod_top:
            st.error(err_mod_top)
            modulos_mod = []
    
        if modulos_mod:
            df_mod = pd.DataFrame(modulos_mod)
            cards = [
                ("orange", "extension", "Módulos registrados", len(df_mod)),
                ("blue", "route", "Usados en al menos un pipeline", int((df_mod["pipelines_count"] > 0).sum())),
            ]
            for i, (col, (color, icon, label, value)) in enumerate(zip(st.columns(2), cards)):
                with col:
                    metric_card(f"tarjeta_{i}", color, icon, label, value)
            st.space("small")
        else:
            df_mod = pd.DataFrame()

        if not modulos_mod:
            st.info("Todavía no hay módulos en el catálogo. Creá uno en la pestaña **Crear**.",
                    icon=":material/inbox:")
        else:
            cols = st.columns(3)
            for i, m in enumerate(modulos_mod):
                with cols[i % 3].container(border=True, key=f"tarjeta_mod_{m['id_p']}"):
                    st.markdown(f"**{m['name_p']}** :orange-badge[v{m['version_p']}]")
                    st.caption(m.get("desc_p") or "Sin descripción.")
                    usado = m["pipelines_count"]
                    fecha = str(m.get("date_p") or "—").replace("T", " ")[:16]
                    st.markdown(f":gray[:material/calendar_today:] :gray[{fecha}] "
                                + (f":blue-badge[:material/route: en {usado} pipeline(s)]" if usado
                                   else ":gray-badge[sin usar]"))
                    if st.button("Ver parámetros", icon=":material/tune:", key=f"btn_card_{m['id_p']}",
                                 width="stretch"):
                        with st.spinner("Cargando detalle…"):
                            detalle, err_det = fetch(f"/preprocessing/modules/{m['id_p']}")
                        if err_det:
                            st.error(err_det)
                        elif _tiene_dialog:
                            _mostrar_dialogo_params(detalle)
                        else:
                            st.session_state["modulo_expandido"] = detalle

            if not _tiene_dialog and st.session_state.get("modulo_expandido"):
                detalle = st.session_state["modulo_expandido"]
                with st.expander(f"Parámetros de {detalle['name_p']} v{detalle['version_p']}", expanded=True):
                    if detalle.get("desc_p"):
                        st.caption(detalle["desc_p"])
                    _render_params(detalle.get("params_p"))

    # ── Sub-tab: Ver Tabla ───────────────────────────────────────────────
    with sub_ver_tabla:
        if not modulos_mod:
            st.info("Todavía no hay módulos en el catálogo. Creá uno en la pestaña **Crear**.",
                    icon=":material/inbox:")
        else:
            st.dataframe(
                df_mod[["name_p", "version_p", "desc_p", "date_p", "pipelines_count"]].rename(
                    columns={
                        "name_p": "Nombre",
                        "version_p": "Versión",
                        "desc_p": "Descripción",
                        "date_p": "Fecha",
                        "pipelines_count": "Pipelines",
                    }
                ),
                width="stretch",
                hide_index=True,
            )

            st.markdown("**Ver parámetros de un módulo**")
            nombres_t = {f"{m['name_p']} (v{m['version_p']})": m["id_p"] for m in modulos_mod}
            seleccion_t = st.selectbox("Módulo", list(nombres_t.keys()), key="select_modulo_tabla")
            if st.button("Ver parámetros", icon=":material/tune:", key="btn_params_tabla"):
                id_p = nombres_t[seleccion_t]
                with st.spinner("Cargando detalle…"):
                    detalle, err_det = fetch(f"/preprocessing/modules/{id_p}")
                if err_det:
                    st.error(err_det)
                elif _tiene_dialog:
                    _mostrar_dialogo_params(detalle)
                else:
                    with st.expander(f"Parámetros de {detalle['name_p']} v{detalle['version_p']}", expanded=True):
                        if detalle.get("desc_p"):
                            st.caption(detalle["desc_p"])
                        _render_params(detalle.get("params_p"))

    # ── Sub-tab: Crear ───────────────────────────────────────────────────
    with sub_crear:
        st.warning("**Zona debug:** crear módulos de preprocesamiento puede dar errores si no existen "
                   "los recursos necesarios.", icon=":material/build:")
        with st.form("form_crear_modulo", clear_on_submit=True):
            name_p = st.text_input("Nombre *", placeholder="p. ej. eliminar_stopwords")
            version_p = st.text_input("Versión *", placeholder="p. ej. 1.0.0")
            desc_p = st.text_area("Descripción")
            params_p_raw = st.text_area(
                "Parámetros (JSON, opcional)",
                placeholder='{"stopwords_file": "es_v2.txt"}',
                help="Dejalo vacío si el módulo no necesita parámetros.",
            )
            crear_mod = st.form_submit_button("Crear módulo", icon=":material/add:", type="primary")

        if crear_mod:
            if not name_p.strip() or not version_p.strip():
                st.error("Nombre y versión son obligatorios.")
            else:
                params_p = None
                if params_p_raw.strip():
                    try:
                        params_p = json.loads(params_p_raw)
                    except json.JSONDecodeError as e:
                        st.error(f"El JSON de parámetros no es válido: {e}")
                        st.stop()
                data_m, err_m = api(
                    "POST",
                    "/preprocessing/modules",
                    json={
                        "name_p": name_p.strip(),
                        "version_p": version_p.strip(),
                        "desc_p": desc_p.strip() or None,
                        "params_p": params_p,
                    },
                )
                if err_m:
                    st.error(err_m)
                else:
                    st.success(f"Módulo **{name_p}** creado (id {data_m['id_p']}).", icon=":material/check_circle:")
                    st.cache_data.clear()

    # ── Sub-tab: Editar / borrar ─────────────────────────────────────────
    with sub_editar:
        st.warning("**Zona debug:** editar módulos de preprocesamiento puede dar errores si no existen "
                   "los recursos necesarios.", icon=":material/build:")
        if not modulos_mod:
            st.info("Todavía no hay módulos para editar.", icon=":material/inbox:")
        else:
            nombres_m = {f"{m['name_p']} (v{m['version_p']}) · id {m['id_p']}": m["id_p"] for m in modulos_mod}
            seleccion_m = st.selectbox("Módulo", list(nombres_m.keys()), key="modulo_editar_select")
            id_p_m = nombres_m[seleccion_m]

            detalle_m, err_dm = fetch(f"/preprocessing/modules/{id_p_m}")
            if err_dm:
                st.error(err_dm)
            else:
                with st.form(f"form_editar_modulo_{id_p_m}"):
                    name_p_m = st.text_input("Nombre *", value=detalle_m["name_p"])
                    version_p_m = st.text_input("Versión *", value=detalle_m["version_p"])
                    desc_p_m = st.text_area("Descripción", value=detalle_m.get("desc_p") or "")
                    params_actuales = detalle_m.get("params_p")
                    params_p_m_raw = st.text_area(
                        "Parámetros (JSON)",
                        value=json.dumps(params_actuales, ensure_ascii=False, indent=2) if params_actuales else "",
                    )
                    guardar_m = st.form_submit_button("Guardar cambios", icon=":material/save:", type="primary")

                if guardar_m:
                    if not name_p_m.strip() or not version_p_m.strip():
                        st.error("Nombre y versión son obligatorios.")
                    else:
                        params_p_m = None
                        if params_p_m_raw.strip():
                            try:
                                params_p_m = json.loads(params_p_m_raw)
                            except json.JSONDecodeError as e:
                                st.error(f"El JSON de parámetros no es válido: {e}")
                                st.stop()
                        _, err_upd_m = api(
                            "PATCH",
                            f"/preprocessing/modules/{id_p_m}",
                            json={
                                "name_p": name_p_m.strip(),
                                "version_p": version_p_m.strip(),
                                "desc_p": desc_p_m.strip() or None,
                                "params_p": params_p_m,
                            },
                        )
                        if err_upd_m:
                            st.error(err_upd_m)
                        else:
                            st.success("Módulo actualizado.", icon=":material/check_circle:")
                            st.cache_data.clear()

                st.space("small")
                st.markdown(":red[:material/warning:] **Zona de riesgo**")
                st.caption("No se puede borrar un módulo que esté en uso en algún pipeline.")
                confirmar_m = st.checkbox(
                    f"Confirmo que quiero borrar «{seleccion_m}»", key=f"conf_del_mod_{id_p_m}"
                )
                if st.button("Borrar módulo", icon=":material/delete:", disabled=not confirmar_m,
                             key=f"btn_del_mod_{id_p_m}"):
                    _, err_del_m = api("DELETE", f"/preprocessing/modules/{id_p_m}")
                    if err_del_m:
                        st.error(err_del_m)
                    else:
                        st.success(f"Módulo «{seleccion_m}» eliminado.")
                        st.cache_data.clear()
                        st.rerun()