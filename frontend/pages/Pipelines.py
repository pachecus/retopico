"""
Página: Preprocesamiento — Pipelines y Módulos.

Estructura de la página (2 tabs de primer nivel, con sub-tabs adentro):

- 📋 Pipelines
    - 📋 Ver:     tarjetas con los pipelines disponibles y diagrama de flujo
                  detallado de la secuencia (name_p, version_p) ordenada por
                  order_ps.
    - ➕ Crear:    alta de un pipeline nuevo (name_pp, desc_pp) y su secuencia
                  inicial de pasos.
    - ✏️ Editar:  modificar name_pp/desc_pp de un pipeline existente,
                  reordenar/agregar/quitar pasos de su secuencia, y borrarlo.
    - 🧪 Sandbox: split-screen para comparar mensajes antes/después de un
                  pipeline ya ejecutado (`messages.message_m` vs
                  `message_versions.clean_message_mv`).

- 🧩 Módulos
    - 📋 Ver:            catálogo en tarjetas, con modal de parámetros.
    - 📋 Ver Tabla:      catálogo en tabla, con selector + modal de parámetros.
    - ➕ Crear:           alta de un módulo nuevo (name_p, version_p, desc_p,
                          params_p en JSON).
    - ✏️ Editar:         edición y borrado de un módulo existente.

Los datos se leen y escriben a través de la API REST (`/preprocessing/*`,
`/mensajes/*`, `/social-media`).
"""

import json
import os
import sys
from datetime import date, timedelta
from html import escape

import pandas as pd
import requests
import streamlit as st

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from components.sidebar import render_sidebar

API_BASE = os.getenv("API_BASE_URL", "http://api:8404")

st.set_page_config(
    page_title="Preprocesamiento — uy-social",
    page_icon="🔀",
    layout="wide",
    initial_sidebar_state="expanded",
)

# ── Estilos (unificados: pipelines + módulos + sandbox) ───────────────────────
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

    /* ── Tarjetas de pipeline ── */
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

    /* ── Flujo horizontal (diagrama de secuencia) ── */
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

    /* ── Tarjetas de módulo (catálogo) ── */
    .modulo-card {
        background:#1e293b;
        border:1px solid #334155;
        border-radius:10px;
        padding:.9rem 1.1rem;
        margin-bottom:.6rem;
    }
    .modulo-card .nombre { color:#f1f5f9; font-size:1.05rem; font-weight:700; }
    .modulo-card .version {
        display:inline-block;
        background:#334155;
        color:#93c5fd;
        border-radius:999px;
        padding:.05rem .6rem;
        font-size:.72rem;
        margin-left:.5rem;
        font-weight:600;
    }
    .modulo-card .desc { color:#94a3b8; font-size:.85rem; margin:.35rem 0; }
    .modulo-card .meta { color:#64748b; font-size:.75rem; }

    .param-kv {
        display:flex;
        justify-content:space-between;
        border-bottom:1px solid #334155;
        padding:.35rem 0;
        font-size:.85rem;
    }
    .param-kv .k { color:#93c5fd; font-family:monospace; }
    .param-kv .v { color:#e2e8f0; font-family:monospace; text-align:right; }

    /* ── Sandbox: split-screen antes/después ── */
    .split-col {
        background:#1e293b;
        border:1px solid #334155;
        border-radius:10px;
        padding:.9rem 1rem;
        height:100%;
    }
    .split-col.antes { border-left:3px solid #f87171; }
    .split-col.despues { border-left:3px solid #4ade80; }
    .split-col .titulo { font-weight:700; font-size:.8rem; letter-spacing:.03em; text-transform:uppercase; margin-bottom:.5rem; }
    .split-col.antes .titulo { color:#f87171; }
    .split-col.despues .titulo { color:#4ade80; }
    .split-col .texto { color:#e2e8f0; font-size:.88rem; white-space:pre-wrap; }

    .steps-track { display:flex; flex-direction:column; gap:.4rem; align-items:center; padding-top:.4rem; }
    .steps-track .step-pill {
        background:#334155;
        border:1px solid #3b82f6;
        color:#93c5fd;
        border-radius:999px;
        padding:.15rem .7rem;
        font-size:.72rem;
        font-family:monospace;
        white-space:nowrap;
    }
    .steps-track .connector { color:#3b82f6; font-size:.9rem; }

    .meta-line { color:#64748b; font-size:.75rem; margin-bottom:.5rem; }
    </style>
    """,
    unsafe_allow_html=True,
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
            "pestaña **🧩 Módulos → ➕ Crear** antes de armar un pipeline."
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


# ══════════════════════════════════════════════════════════════════════════
# Helpers de renderizado — Sandbox
# ══════════════════════════════════════════════════════════════════════════
def cargar_redes_sociales():
    data, err = fetch("/social-media")
    if err or not data:
        return []
    return data


def render_steps_track(pasos: list[dict]):
    """Columna central del sandbox: lista vertical de pasos, en orden, todos
    marcados como 'atravesados' porque el mensaje ya tiene una versión
    limpia para este pipeline (o no la tendría)."""
    piezas = ["<div class='steps-track'>"]
    for i, paso in enumerate(pasos):
        piezas.append(f"<div class='step-pill'>✓ {paso['order_ps']}. {paso['name_p']} v{paso['version_p']}</div>")
        if i < len(pasos) - 1:
            piezas.append("<div class='connector'>↓</div>")
    piezas.append("</div>")
    st.markdown("".join(piezas), unsafe_allow_html=True)


# ══════════════════════════════════════════════════════════════════════════
# Helpers de renderizado — Módulos (catálogo + parámetros)
# ══════════════════════════════════════════════════════════════════════════
def _render_params(params: dict | list | None):
    """Renderiza `params_p` como árbol JSON navegable y, si es un dict plano
    (o casi plano), también como tabla clave-valor más fácil de leer."""
    if params is None:
        st.info("Este módulo no tiene parámetros registrados.", icon="ℹ️")
        return

    st.json(params, expanded=True)

    if isinstance(params, dict) and params:
        st.markdown("**Vista clave-valor**")
        filas_html = ""
        for k, v in params.items():
            v_repr = v if not isinstance(v, (dict, list)) else f"{type(v).__name__} ({len(v)} elementos)"
            filas_html += f"<div class='param-kv'><span class='k'>{k}</span><span class='v'>{v_repr}</span></div>"
        st.markdown(f"<div>{filas_html}</div>", unsafe_allow_html=True)


# Compatibilidad: st.dialog es relativamente nuevo (Streamlit >= 1.31). Si no
# existe en la versión instalada, caemos a un expander en la misma página.
_tiene_dialog = hasattr(st, "dialog")

if _tiene_dialog:

    @st.dialog("Parámetros del módulo", width="large")
    def _mostrar_dialogo_params(modulo: dict):
        st.markdown(
            f"### {modulo['name_p']} "
            f"<span style='color:#93c5fd;font-size:.85rem'>v{modulo['version_p']}</span>",
            unsafe_allow_html=True,
        )
        if modulo.get("desc_p"):
            st.caption(modulo["desc_p"])
        st.divider()
        _render_params(modulo.get("params_p"))


# ── Contenido ─────────────────────────────────────────────────────────────────
st.title("🔀 Preprocesamiento — Pipelines y Módulos")
st.markdown(
    "Un **pipeline** es una secuencia ordenada de **módulos** de "
    "preprocesamiento (tokenizar, quitar stopwords, normalizar, etc.). "
    "Desde acá se pueden ver, crear, editar y probar pipelines, y administrar "
    "el catálogo de módulos."
)
st.divider()

tab_pipelines, tab_modulos = st.tabs(["🔀 Pipelines", "🧩 Módulos"])

# ══════════════════════════════════════════════════════════════════════════
# TAB PRINCIPAL: Pipelines
# ══════════════════════════════════════════════════════════════════════════
with tab_pipelines:
    tab_ver, tab_sandbox, tab_crear, tab_editar = st.tabs(
        ["📋 Ver", "🧪 Sandbox", "➕ Crear", "✏️ Editar"]
    )

    # ── Sub-tab: Ver ─────────────────────────────────────────────────────
    with tab_ver:
        with st.spinner("Cargando pipelines..."):
            pipelines, err = fetch("/preprocessing/pipelines")

        if err:
            st.error(err)
        elif not pipelines:
            st.info("Todavía no hay pipelines registrados. Creá uno en la pestaña **➕ Crear**.", icon="🔀")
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

    # ── Sub-tab: Sandbox ─────────────────────────────────────────────────
    with tab_sandbox:
        st.subheader("🧪 Comparador de mensajes")
        st.caption(
            "Elegí un pipeline ya ejecutado y mirá lado a lado el mensaje "
            "original y el resultado limpio, con los pasos que atravesó en el medio."
        )

        with st.spinner("Cargando pipelines..."):
            pipelines_sb, err_pp_sb = fetch("/preprocessing/pipelines")
        redes_sociales_sb = cargar_redes_sociales()

        if err_pp_sb:
            st.error(err_pp_sb)
        elif not pipelines_sb:
            st.info("Todavía no hay pipelines registrados.", icon="🧪")
        else:
            col_f1, col_f2, col_f3 = st.columns([1.3, 1, 1])

            with col_f1:
                nombres_pp_sb = {f"{p['name_pp']} ({p['steps_count']} pasos)": p["id_pp"] for p in pipelines_sb}
                seleccion_pp_sb = st.selectbox("Pipeline", list(nombres_pp_sb.keys()), key="sandbox_pipeline_select")
                id_pp_sb = nombres_pp_sb[seleccion_pp_sb]

            with col_f2:
                hoy = date.today()
                rango_fechas = st.date_input(
                    "Rango de fechas (opcional)",
                    value=(hoy - timedelta(days=365), hoy),
                    help="Filtra por la fecha del mensaje original.",
                    key="sandbox_rango_fechas",
                )

            with col_f3:
                if redes_sociales_sb:
                    opciones_sm = ["Todas"] + [rs["name_sm"] for rs in redes_sociales_sb]
                    red_social_sel = st.selectbox("Red social (opcional)", opciones_sm, key="sandbox_red_social")
                else:
                    red_social_sel = "Todas"

            fecha_inicio = fecha_fin = None
            if isinstance(rango_fechas, tuple) and len(rango_fechas) == 2:
                fecha_inicio, fecha_fin = rango_fechas
            elif isinstance(rango_fechas, date):
                fecha_inicio = fecha_fin = rango_fechas

            id_sm = None
            if red_social_sel != "Todas" and redes_sociales_sb:
                id_sm = next((rs["id_sm"] for rs in redes_sociales_sb if rs["name_sm"] == red_social_sel), None)

            # Detalle del pipeline elegido (para la pista central de pasos)
            with st.spinner("Cargando pasos del pipeline..."):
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

                    with st.spinner("Calculando mensajes procesados disponibles..."):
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
                                icon="🔎",
                            )
                        else:
                            st.metric("🧪 Mensajes procesados disponibles", f"{cantidad_disponible:,}".replace(",", "."))

                    with st.form("form_sandbox"):
                        tope = min(30, cantidad_disponible) if cantidad_disponible else 30
                        tope = max(tope, 3)
                        valor_default = min(5, tope)

                        cantidad = st.slider("Cantidad a comparar", min_value=1, max_value=tope, value=valor_default)
                        submitted = st.form_submit_button(
                            "🎲 Muestrear y comparar",
                            use_container_width=True,
                            disabled=bool(cantidad_disponible == 0 or cantidad_disponible is None),
                        )

                    if submitted:
                        params = dict(params_conteo)
                        params["cantidad"] = cantidad
                        with st.spinner("Muestreando mensajes..."):
                            resultados, err = fetch("/preprocessing/sandbox/muestreo", params=params, timeout=45)

                        if err:
                            st.error(err)
                        elif not resultados:
                            st.info("No se encontraron mensajes procesados que cumplan ese filtro.", icon="🔎")
                        else:
                            st.session_state["sandbox_resultados"] = resultados
                            st.session_state["sandbox_pasos"] = pasos_pipeline_sb
                            st.session_state["sandbox_pipeline_nombre"] = detalle_pp_sb["name_pp"]

                    resultados = st.session_state.get("sandbox_resultados")
                    if resultados:
                        st.divider()
                        st.subheader(f"Comparación — pipeline «{st.session_state.get('sandbox_pipeline_nombre', '')}»")

                        pasos_guardados = st.session_state.get("sandbox_pasos", [])

                        for m in resultados:
                            st.markdown(
                                f"<div class='meta-line'>#{m['id_m']} &nbsp;|&nbsp; {escape(str(m['red_social']))} › "
                                f"{escape(str(m['foro']))} › {escape(str(m['thread']))} "
                                f"&nbsp;|&nbsp; {escape(str(m['fecha']))} &nbsp;|&nbsp; procesado {escape(str(m['fecha_procesado']))}</div>",
                                unsafe_allow_html=True,
                            )
                            col_antes, col_centro, col_despues = st.columns([2, 1, 2])

                            with col_antes:
                                st.markdown(
                                    f"<div class='split-col antes'><div class='titulo'>Antes</div>"
                                    f"<div class='texto'>{escape(str(m['mensaje_original']))}</div></div>",
                                    unsafe_allow_html=True,
                                )
                            with col_centro:
                                if pasos_guardados:
                                    render_steps_track(pasos_guardados)
                                else:
                                    st.caption("Sin pasos configurados.")
                            with col_despues:
                                texto_limpio = m.get("mensaje_limpio") or "*(sin texto limpio registrado)*"
                                st.markdown(
                                    f"<div class='split-col despues'><div class='titulo'>Después</div>"
                                    f"<div class='texto'>{escape(str(texto_limpio))}</div></div>",
                                    unsafe_allow_html=True,
                                )
                            st.write("")  # separación entre mensajes

                        df_sb = pd.DataFrame(resultados)
                        csv = df_sb.to_csv(index=False).encode("utf-8")
                        st.download_button(
                            "⬇️ Descargar comparación (CSV)",
                            data=csv,
                            file_name="sandbox_comparacion_mensajes.csv",
                            mime="text/csv",
                            key="sandbox_download_csv",
                        )

    # ── Sub-tab: Crear ───────────────────────────────────────────────────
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

    # ── Sub-tab: Editar ──────────────────────────────────────────────────
    with tab_editar:
        st.subheader("✏️ Editar pipeline existente")
        st.warning("⚠️ **Zona Debug:** Editar pipelines puede afectar preprocesamientos ya hechos. Usar con cuidado.", icon="🛠️")

        aviso_pipeline = st.session_state.pop("pipeline_aviso", None)
        if aviso_pipeline:
            st.success(aviso_pipeline)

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
                        # La secuencia va sólo si se guardó el nombre: si no, la
                        # pantalla mostraría un error con los pasos ya cambiados.
                        if err_upd:
                            st.error(err_upd)
                        else:
                            _, err_seq = api(
                                "PUT",
                                f"/preprocessing/pipelines/{id_pp_e}/sequence",
                                json={"secuencia": secuencia_e},
                            )
                            if err_seq:
                                st.error(f"Se guardaron el nombre y la descripción, pero no la secuencia: {err_seq}")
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
                        # Se guarda para después del rerun: lo que se dibuja antes
                        # de `st.rerun` no se llega a ver.
                        st.session_state["pipeline_aviso"] = f"Pipeline «{seleccion_e}» eliminado."
                        st.cache_data.clear()
                        st.rerun()

# ══════════════════════════════════════════════════════════════════════════
# TAB PRINCIPAL: Módulos
# ══════════════════════════════════════════════════════════════════════════
with tab_modulos:
    sub_ver, sub_ver_tabla, sub_crear, sub_editar = st.tabs(
        ["🗂️ Tarjetas", "📋 Tabla", "➕ Crear", "✏️ Editar"]
    )

    # ── Sub-tab: Ver (tarjetas) ──────────────────────────────────────────
    with sub_ver:
        with st.spinner("Cargando módulos..."):
                modulos_mod, err_mod_top = fetch("/preprocessing/modules")
        
        if err_mod_top:
            st.error(err_mod_top)
            modulos_mod = []
    
        if modulos_mod:
            df_mod = pd.DataFrame(modulos_mod)
            c1, c2 = st.columns(2)
            c1.metric("🧩 Módulos registrados", len(df_mod))
            c2.metric("🔗 Usados en al menos 1 pipeline", int((df_mod["pipelines_count"] > 0).sum()))
            st.divider()
        else:
            df_mod = pd.DataFrame()

        if not modulos_mod:
            st.info("Todavía no hay módulos en el catálogo. Creá uno en la pestaña **➕ Crear**.", icon="🧩")
        else:
            cols = st.columns(3)
            for i, m in enumerate(modulos_mod):
                with cols[i % 3]:
                    st.markdown(
                        f"""
                        <div class='modulo-card'>
                            <div class='nombre'>{m['name_p']}<span class='version'>v{m['version_p']}</span></div>
                            <div class='desc'>{m.get('desc_p') or 'Sin descripción.'}</div>
                            <div class='meta'>📅 {m.get('date_p') or '—'} &nbsp;|&nbsp; 🔗 usado en {m['pipelines_count']} pipeline(s)</div>
                        </div>
                        """,
                        unsafe_allow_html=True,
                    )
                    if st.button("Ver parámetros", key=f"btn_card_{m['id_p']}", use_container_width=True):
                        with st.spinner("Cargando detalle..."):
                            detalle, err_det = fetch(f"/preprocessing/modules/{m['id_p']}")
                        if err_det:
                            st.error(err_det)
                        elif _tiene_dialog:
                            _mostrar_dialogo_params(detalle)
                        else:
                            st.session_state["modulo_expandido"] = detalle

            if not _tiene_dialog and st.session_state.get("modulo_expandido"):
                detalle = st.session_state["modulo_expandido"]
                st.divider()
                with st.expander(f"Parámetros de {detalle['name_p']} v{detalle['version_p']}", expanded=True):
                    if detalle.get("desc_p"):
                        st.caption(detalle["desc_p"])
                    _render_params(detalle.get("params_p"))

    # ── Sub-tab: Ver Tabla ───────────────────────────────────────────────
    with sub_ver_tabla:
        if not modulos_mod:
            st.info("Todavía no hay módulos en el catálogo. Creá uno en la pestaña **➕ Crear**.", icon="🧩")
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
                use_container_width=True,
                hide_index=True,
            )

            st.markdown("**Ver parámetros de un módulo**")
            nombres_t = {f"{m['name_p']} (v{m['version_p']})": m["id_p"] for m in modulos_mod}
            seleccion_t = st.selectbox("Módulo", list(nombres_t.keys()), key="select_modulo_tabla")
            if st.button("🔍 Ver parámetros", key="btn_params_tabla"):
                id_p = nombres_t[seleccion_t]
                with st.spinner("Cargando detalle..."):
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
        st.warning("⚠️ **Zona Debug:** Crear Módulos de Preprocesamiento puede dar errores si no existen los recursos necesarios.", icon="🛠️")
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

    # ── Sub-tab: Editar / borrar ─────────────────────────────────────────
    with sub_editar:
        st.warning("⚠️ **Zona Debug:** Editar Módulos de Preprocesamiento puede dar errores si no existen los recursos necesarios.", icon="🛠️")

        aviso_modulo = st.session_state.pop("modulo_aviso", None)
        if aviso_modulo:
            st.success(aviso_modulo)
        if not modulos_mod:
            st.info("Todavía no hay módulos para editar.", icon="🧩")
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
                        st.session_state["modulo_aviso"] = f"Módulo «{seleccion_m}» eliminado."
                        st.cache_data.clear()
                        st.rerun()