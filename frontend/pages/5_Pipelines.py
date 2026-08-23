"""
Página: Gestor de Pipelines de Preprocesamiento.

Pestañas:
- Ver: tarjetas con los pipelines disponibles y diagrama de flujo detallado
  de la secuencia (name_p, version_p) ordenada por order_ps.
- Crear pipeline: alta de un pipeline nuevo (name_pp, desc_pp) y su
  secuencia inicial de pasos.
- Editar / secuencia: modificar name_pp/desc_pp de un pipeline existente,
  reordenar/agregar/quitar pasos de su secuencia, y borrarlo.
- Módulos: catálogo de pasos de preprocesamiento (alta, edición y borrado).

Los datos se leen y escriben a través de la API REST (`/preprocessing/*`).
"""

import json
import os
import sys

import requests
import streamlit as st

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from components.sidebar import render_sidebar

API_BASE = os.getenv("API_BASE_URL", "http://api:8404")

st.set_page_config(
    page_title="Pipelines — uy-social",
    page_icon="🔀",
    layout="wide",
    initial_sidebar_state="expanded",
)

# ── Estilos ─────────────────────────────────────────────────────────────────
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

    .pipeline-card {
        background:#1e293b;
        border:1px solid #334155;
        border-radius:10px;
        padding:.9rem 1.1rem;
        margin-bottom:.6rem;
    }
    .pipeline-card .nombre { color:#f1f5f9; font-size:1.05rem; font-weight:700; }
    .pipeline-card .desc { color:#94a3b8; font-size:.85rem; margin:.35rem 0; }
    .pipeline-card .badge {
        display:inline-block;
        background:#334155;
        color:#86efac;
        border-radius:999px;
        padding:.05rem .6rem;
        font-size:.72rem;
        font-weight:600;
    }

    /* ── Flujo horizontal ── */
    .flow-wrapper {
        display:flex;
        align-items:stretch;
        overflow-x:auto;
        padding:1.2rem .2rem 1.6rem .2rem;
        gap:0;
    }
    .flow-step {
        min-width:190px;
        max-width:220px;
        background:#1e293b;
        border:1px solid #3b82f6;
        border-radius:12px;
        padding:.8rem .9rem;
        box-shadow:0 0 0 1px rgba(59,130,246,.15);
        flex-shrink:0;
    }
    .flow-step .order-badge {
        display:inline-flex;
        align-items:center;
        justify-content:center;
        width:22px; height:22px;
        border-radius:50%;
        background:#3b82f6;
        color:white;
        font-size:.72rem;
        font-weight:700;
        margin-bottom:.4rem;
    }
    .flow-step .nombre { color:#f1f5f9; font-weight:700; font-size:.92rem; }
    .flow-step .version {
        display:block;
        color:#93c5fd;
        font-size:.72rem;
        font-family:monospace;
        margin-top:.15rem;
    }
    .flow-arrow {
        display:flex;
        align-items:center;
        justify-content:center;
        min-width:36px;
        color:#3b82f6;
        font-size:1.3rem;
        flex-shrink:0;
    }

    .module-pill {
        display:inline-block;
        background:#1e293b;
        border:1px solid #334155;
        color:#e2e8f0;
        border-radius:8px;
        padding:.5rem .8rem;
        margin:.2rem 0;
        font-size:.85rem;
    }
    </style>
    """,
    unsafe_allow_html=True,
)

render_sidebar()


# ── Helper de red ────────────────────────────────────────────────────────────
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


def render_flujo(pasos: list[dict]):
    """Diagrama de flujo horizontal: un nodo por paso, ordenado por
    order_ps, con flechas entre pasos consecutivos."""
    piezas = ["<div class='flow-wrapper'>"]
    for i, paso in enumerate(pasos):
        piezas.append(
            f"""
            <div class='flow-step'>
                <span class='order-badge'>{paso['order_ps']}</span>
                <div class='nombre'>{paso['name_p']}</div>
                <span class='version'>v{paso['version_p']}</span>
            </div>
            """
        )
        if i < len(pasos) - 1:
            piezas.append("<div class='flow-arrow'>➜</div>")
    piezas.append("</div>")
    st.markdown("".join(piezas), unsafe_allow_html=True)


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
            "pestaña **🧩 Módulos** antes de armar un pipeline."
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
        st.info("Elegí al menos un módulo para definir la secuencia.", icon="🧭")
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
        use_container_width=True,
        key=f"{key_prefix}_orden_editor",
    )

    secuencia_final = [f["id_p"] for f in sorted(editado, key=lambda f: f["orden"])]
    return secuencia_final


# ── Contenido ─────────────────────────────────────────────────────────────────
st.title("🔀 Pipelines de Preprocesamiento")
st.markdown(
    "Un **pipeline** es una secuencia ordenada de módulos de preprocesamiento. "
    "Desde acá se pueden ver, crear, editar y administrar sus módulos."
)
st.divider()

tab_ver, tab_crear, tab_editar, tab_modulos = st.tabs(
    ["📋 Ver pipelines", "➕ Crear pipeline", "✏️ Editar / secuencia", "🧩 Módulos"]
)

# ══════════════════════════════════════════════════════════════════════════
# TAB: Ver
# ══════════════════════════════════════════════════════════════════════════
with tab_ver:
    with st.spinner("Cargando pipelines..."):
        pipelines, err = fetch("/preprocessing/pipelines")

    if err:
        st.error(err)
    elif not pipelines:
        st.info("Todavía no hay pipelines registrados. Creá uno en la pestaña **➕ Crear pipeline**.", icon="🔀")
    else:
        cols = st.columns(3)
        for i, p in enumerate(pipelines):
            with cols[i % 3]:
                st.markdown(
                    f"""
                    <div class='pipeline-card'>
                        <div class='nombre'>{p['name_pp']}</div>
                        <div class='desc'>{p.get('desc_pp') or 'Sin descripción.'}</div>
                        <span class='badge'>🔗 {p['steps_count']} paso(s)</span>
                    </div>
                    """,
                    unsafe_allow_html=True,
                )

        st.divider()
        st.subheader("🧭 Diagrama de flujo")

        nombres = {p["name_pp"]: p["id_pp"] for p in pipelines}
        seleccion = st.selectbox("Pipeline a visualizar", list(nombres.keys()), key="ver_select")
        id_pp = nombres[seleccion]

        with st.spinner("Cargando detalle del pipeline..."):
            detalle, err_det = fetch(f"/preprocessing/pipelines/{id_pp}")

        if err_det:
            st.error(err_det)
        else:
            st.markdown(
                f"**{detalle['name_pp']}**" + (f" — {detalle['desc_pp']}" if detalle.get("desc_pp") else "")
            )
            pasos = detalle["pasos"]
            if not pasos:
                st.info("Este pipeline todavía no tiene pasos configurados.", icon="🧭")
            else:
                render_flujo(pasos)
                st.markdown("**Parámetros por paso**")
                st.caption("Expandí cada paso para ver los parámetros del módulo correspondiente.")
                for paso in pasos:
                    with st.expander(f"Paso {paso['order_ps']} · {paso['name_p']} (v{paso['version_p']})"):
                        if paso.get("params_p") is None:
                            st.info("Este módulo no tiene parámetros registrados.", icon="ℹ️")
                        else:
                            st.json(paso["params_p"], expanded=True)

# ══════════════════════════════════════════════════════════════════════════
# TAB: Crear pipeline
# ══════════════════════════════════════════════════════════════════════════
with tab_crear:
    st.subheader("➕ Nuevo pipeline")

    modulos_crear, err_mod = fetch("/preprocessing/modules")
    if err_mod:
        st.error(err_mod)
        modulos_crear = []

    with st.form("form_crear_pipeline", clear_on_submit=False):
        name_pp = st.text_input("Nombre del pipeline *", placeholder="p. ej. limpieza_basica_v1")
        desc_pp = st.text_area("Descripción", placeholder="Qué hace este pipeline, para qué se usa...")
        st.markdown("**Secuencia de pasos**")
        secuencia = selector_secuencia(modulos_crear, [], key_prefix="crear")
        submit_crear = st.form_submit_button("Crear pipeline", type="primary")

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
                st.success(f"✅ Pipeline **{name_pp}** creado correctamente (id {id_pp_nuevo}).")
                st.cache_data.clear()

# ══════════════════════════════════════════════════════════════════════════
# TAB: Editar / secuencia
# ══════════════════════════════════════════════════════════════════════════
with tab_editar:
    st.subheader("✏️ Editar pipeline existente")

    pipelines_editar, err_pe = fetch("/preprocessing/pipelines")
    if err_pe:
        st.error(err_pe)
        pipelines_editar = []

    if not pipelines_editar:
        st.info("Todavía no hay pipelines para editar.", icon="✏️")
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
                guardar = st.form_submit_button("Guardar cambios", type="primary")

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
                        st.success("✅ Pipeline actualizado correctamente.")
                        st.cache_data.clear()

            st.divider()
            st.markdown("**Zona de riesgo**")
            confirmar = st.checkbox(f"Confirmo que quiero borrar el pipeline «{seleccion_e}»", key=f"conf_del_{id_pp_e}")
            if st.button("🗑️ Borrar pipeline", disabled=not confirmar, key=f"btn_del_{id_pp_e}"):
                _, err_del = api("DELETE", f"/preprocessing/pipelines/{id_pp_e}")
                if err_del:
                    st.error(err_del)
                else:
                    st.success(f"Pipeline «{seleccion_e}» eliminado.")
                    st.cache_data.clear()
                    st.rerun()

# ══════════════════════════════════════════════════════════════════════════
# TAB: Módulos (catálogo)
# ══════════════════════════════════════════════════════════════════════════
with tab_modulos:
    st.subheader("🧩 Catálogo de módulos de preprocesamiento")

    modulos_tab, err_mt = fetch("/preprocessing/modules")
    if err_mt:
        st.error(err_mt)
        modulos_tab = []

    sub_ver, sub_crear, sub_editar = st.tabs(["Ver", "Nuevo módulo", "Editar / borrar"])

    with sub_ver:
        if not modulos_tab:
            st.info("Todavía no hay módulos en el catálogo.", icon="🧩")
        else:
            for m in modulos_tab:
                st.markdown(
                    f"""
                    <div class='module-pill'>
                        <b>{m['name_p']}</b> · v{m['version_p']}
                        &nbsp;—&nbsp; usado en {m['pipelines_count']} pipeline(s)
                        {"<br><span style='color:#94a3b8'>" + m['desc_p'] + "</span>" if m.get('desc_p') else ""}
                    </div>
                    """,
                    unsafe_allow_html=True,
                )

    with sub_crear:
        with st.form("form_crear_modulo", clear_on_submit=True):
            name_p = st.text_input("Nombre *", placeholder="p. ej. eliminar_stopwords")
            version_p = st.text_input("Versión *", placeholder="p. ej. 1.0.0")
            desc_p = st.text_area("Descripción")
            params_p_raw = st.text_area(
                "Parámetros (JSON, opcional)",
                placeholder='{"stopwords_file": "es_v2.txt"}',
                help="Dejalo vacío si el módulo no necesita parámetros.",
            )
            crear_mod = st.form_submit_button("Crear módulo", type="primary")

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
                    st.success(f"✅ Módulo **{name_p}** creado (id {data_m['id_p']}).")
                    st.cache_data.clear()

    with sub_editar:
        if not modulos_tab:
            st.info("Todavía no hay módulos para editar.", icon="🧩")
        else:
            nombres_m = {f"{m['name_p']} (v{m['version_p']}) · id {m['id_p']}": m["id_p"] for m in modulos_tab}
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
                    guardar_m = st.form_submit_button("Guardar cambios", type="primary")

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
                            st.success("✅ Módulo actualizado correctamente.")
                            st.cache_data.clear()

                st.divider()
                st.markdown("**Zona de riesgo**")
                st.caption("No se puede borrar un módulo que esté en uso en algún pipeline.")
                confirmar_m = st.checkbox(
                    f"Confirmo que quiero borrar «{seleccion_m}»", key=f"conf_del_mod_{id_p_m}"
                )
                if st.button("🗑️ Borrar módulo", disabled=not confirmar_m, key=f"btn_del_mod_{id_p_m}"):
                    _, err_del_m = api("DELETE", f"/preprocessing/modules/{id_p_m}")
                    if err_del_m:
                        st.error(err_del_m)
                    else:
                        st.success(f"Módulo «{seleccion_m}» eliminado.")
                        st.cache_data.clear()
                        st.rerun()