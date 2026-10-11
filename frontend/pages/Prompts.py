"""
Página: Prompts del modelo LLM.

Un prompt es lo que el modelo LLM le pide al lenguaje: es para una estrategia
(la forma del proceso: qué pedidos se hacen y en qué orden) y trae, para cada
fase de esa estrategia, una consigna y de 0 a N ejemplos resueltos. Vive en un
archivo YAML del catálogo `backend/lib/prompts_llm/catalogo`, que no está en
git: los prompts se comparten bajando el `.yaml` e importándolo en otra PC.

Las estrategias, sus fases y sus variables vienen de la API
(`/prompt-variables`): una estrategia nueva aparece acá sin tocar esta página.

Los prompts no se editan: "modificar" uno es crear otro a partir de él, que
recuerda de cuál salió. Así cada tarea se puede rastrear al texto exacto con el
que corrió. Un prompt se puede borrar solo si ninguna instancia lo usa.
"""

import html
import os
import sys

import streamlit as st

# Asegurar que components/ esté en el path cuando se corre desde pages/
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from components.api import API_PUBLICA, fetch, subir_archivo
from components.sidebar import render_sidebar
from components.ui import CSS_COMUN

st.set_page_config(
    page_title="Prompts — uy-social",
    page_icon="📝",
    layout="wide",
    initial_sidebar_state="expanded",
)

st.markdown(CSS_COMUN, unsafe_allow_html=True)
st.markdown(
    """
    <style>
    /* El texto de una consigna: legible sobre el fondo oscuro, con sus saltos de línea. */
    .prompt-texto {
        background:#1e293b; color:#e2e8f0; border:1px solid #334155; border-radius:8px;
        padding:.75rem 1rem; font-size:.85rem; margin:0 0 .6rem 0;
    }
    /* Los pasos de una estrategia: el tema oscuro colorea párrafos, no ítems de listas. */
    div[data-testid="stMarkdownContainer"] li { color:#cbd5e1; }
    /* "Bajar .yaml" y "Borrar" con el mismo contraste que el resto de los botones. */
    div[data-testid="stLinkButton"] > a, div[data-testid="stPopover"] button {
        background:#334155; color:#f1f5f9 !important; border:1px solid #475569;
        border-radius:8px; font-weight:600;
    }
    div[data-testid="stLinkButton"] > a:hover, div[data-testid="stPopover"] button:hover {
        background:#475569; border-color:#64748b;
    }
    </style>
    """,
    unsafe_allow_html=True,
)
render_sidebar()

st.title("📝 Prompts del modelo LLM")
st.markdown(
    "Lo que el modelo **LLM** le pide al lenguaje. Cada prompt es para una **estrategia** "
    "(la forma del proceso) y trae, por cada fase, una consigna y de 0 a N ejemplos. Una "
    "instancia del modelo elige uno de estos prompts. Los prompts **no se editan**: para "
    "cambiar uno, creá otro a partir de él. Para compartirlos, bajá el `.yaml` y que lo "
    "importen en la otra PC."
)
st.divider()

aviso = st.session_state.pop("pr_aviso", None)
if aviso:
    (st.error if aviso[0] == "error" else st.success)(aviso[1])

formato, err_formato = fetch("/prompt-variables")
prompts, err_prompts = fetch("/prompts")
if err_formato or err_prompts:
    st.error(f"No se pudo cargar el catálogo de prompts: {err_formato or err_prompts}")
    st.stop()

ESTRATEGIAS = formato["estrategias"]  # {estrategia: {fase: variables}}, en orden
# Cómo se explica cada estrategia y cada fase; vienen junto al contrato, así una
# estrategia nueva llega con su explicación.
EXPLICACIONES = formato.get("explicaciones", {})
FASES_INFO = formato.get("fases", {})
TODAS_LAS_FASES = {f for fases in ESTRATEGIAS.values() for f in fases}
validos = [p for p in prompts if "error" not in p]
nombres = {p["id"]: p["nombre"] for p in validos}


def _titulo(fase: str, numero: int) -> tuple[str, str]:
    info = FASES_INFO.get(fase, {})
    return f"{numero}. {info.get('nombre', fase)}", info.get("que_hace", "")


def _en_simple(estrategia: str) -> str:
    return (EXPLICACIONES.get(estrategia) or {}).get("en_simple", "")


def _explicar(estrategia: str) -> None:
    """El detalle de una estrategia: sus pasos, qué pedidos hace y cuándo conviene."""
    info = EXPLICACIONES.get(estrategia)
    if not info:
        st.caption("Esta estrategia no tiene explicación cargada en lib/prompts_llm.")
        return
    st.markdown(info["resumen"])
    st.markdown("\n".join(f"{n}. {paso}" for n, paso in enumerate(info["pasos"], start=1)))
    st.markdown(f"**Pedidos al LLM:** {info['pedidos']}.")
    st.markdown(f"**Cuándo conviene:** {info['cuando']}")


def _texto(contenido: str) -> None:
    # En una sola línea: una línea en blanco cortaría el bloque HTML y Markdown
    # procesaría el resto del texto como párrafos.
    cuerpo = html.escape(contenido).replace("\n", "<br>")
    st.markdown(f'<div class="prompt-texto">{cuerpo}</div>', unsafe_allow_html=True)


# ── Estado del formulario ─────────────────────────────────────────────────────
# Cada fase guarda su consigna en pr_<fase>_consigna, la cantidad de ejemplos en
# pr_<fase>_n y cada ejemplo en pr_<fase>_ej<i>_entrada / _respuesta. Todo se
# cambia desde callbacks o antes de dibujar los widgets: Streamlit no deja tocar
# un widget ya dibujado en la misma ejecución.

def _limpiar_fases() -> None:
    for clave in list(st.session_state):
        if any(clave.startswith(f"pr_{fase}_") for fase in TODAS_LAS_FASES):
            del st.session_state[clave]


def _llenar_fases(estrategia: str, base: dict) -> None:
    _limpiar_fases()
    for fase in ESTRATEGIAS[estrategia]:
        datos = (base.get("fases") or {}).get(fase) or {}
        ejemplos = datos.get("ejemplos") or []
        st.session_state[f"pr_{fase}_consigna"] = datos.get("consigna") or ""
        st.session_state[f"pr_{fase}_n"] = len(ejemplos)
        for i, ejemplo in enumerate(ejemplos):
            st.session_state[f"pr_{fase}_ej{i}_entrada"] = ejemplo.get("entrada") or ""
            st.session_state[f"pr_{fase}_ej{i}_respuesta"] = ejemplo.get("respuesta") or ""


def _cargar_en_formulario(id_base: str | None) -> None:
    """Llena el formulario: vacío (con la estrategia elegida), o con el
    contenido de otro prompt, incluida su estrategia."""
    base = {}
    if id_base:
        base, err = fetch(f"/prompts/{id_base}")
        if err:
            st.session_state["pr_aviso"] = ("error", f"No se pudo leer el prompt: {err}")
            return
        st.session_state["pr_estrategia"] = base["estrategia"]
    if st.session_state.get("pr_estrategia") not in ESTRATEGIAS:
        st.session_state["pr_estrategia"] = next(iter(ESTRATEGIAS))
    st.session_state["pr_nombre"] = ""
    st.session_state["pr_descripcion"] = base.get("descripcion") or ""
    _llenar_fases(st.session_state["pr_estrategia"], base)


# "De cero" en el selector de punto de partida. No es None porque Streamlit toma
# un selectbox en None como "nada elegido" y muestra "Choose an option".
DE_CERO = ""


def _al_cambiar_estrategia() -> None:
    # Las fases de otra estrategia no encajan: se vacían, y el prompt deja de
    # ser "a partir de" otro.
    st.session_state["pr_base"] = DE_CERO
    _llenar_fases(st.session_state["pr_estrategia"], {})


def _agregar_ejemplo(fase: str) -> None:
    n = st.session_state.get(f"pr_{fase}_n", 0)
    st.session_state[f"pr_{fase}_ej{n}_entrada"] = ""
    st.session_state[f"pr_{fase}_ej{n}_respuesta"] = ""
    st.session_state[f"pr_{fase}_n"] = n + 1


def _quitar_ejemplo(fase: str, i: int) -> None:
    n = st.session_state.get(f"pr_{fase}_n", 0)
    for j in range(i, n - 1):  # corre los de abajo un lugar para arriba
        for campo in ("entrada", "respuesta"):
            st.session_state[f"pr_{fase}_ej{j}_{campo}"] = st.session_state.get(f"pr_{fase}_ej{j + 1}_{campo}", "")
    for campo in ("entrada", "respuesta"):
        st.session_state.pop(f"pr_{fase}_ej{n - 1}_{campo}", None)
    st.session_state[f"pr_{fase}_n"] = n - 1


with st.expander("📖 ¿Qué es una estrategia? Cómo funciona cada una"):
    st.markdown(
        "**En simple:** el modelo LLM encuentra los temas de los mensajes haciéndole "
        "preguntas a un modelo de lenguaje (algo como ChatGPT, pero corriendo en esta "
        "máquina o en el cluster). La **estrategia** es el plan de preguntas: qué le "
        "pregunta, en qué orden y con cuántos mensajes a la vez. El **prompt** es cómo se "
        "formula cada una de esas preguntas, con las palabras exactas."
    )
    st.markdown(
        "**En detalle:** la estrategia define qué pedidos se le hacen al LLM y en qué "
        "orden. Un prompt es para una estrategia y trae una consigna por cada una de sus "
        "fases; la instancia del modelo usa la estrategia del prompt que elige. Los "
        "parámetros de la instancia (`sample_size`, `lote_descubrimiento`, "
        "`lote_asignacion`, `num_topics`) deciden cuántos mensajes entran en cada pedido."
    )
    for nombre_estrategia in ESTRATEGIAS:
        st.markdown(f"#### `{nombre_estrategia}`")
        if _en_simple(nombre_estrategia):
            st.markdown(f"**En simple:** {_en_simple(nombre_estrategia)}")
            st.markdown("**En detalle:**")
        _explicar(nombre_estrategia)

# ══════════════════════════════════════════════════════════════════════════════
# CATÁLOGO
# ══════════════════════════════════════════════════════════════════════════════
st.subheader("📋 Catálogo")

if not prompts:
    st.info(
        "El catálogo está vacío. Creá un prompt más abajo o importá un `.yaml` que te "
        "hayan pasado.",
        icon="ℹ️",
    )

for p in prompts:
    if "error" in p:
        st.warning(f"El archivo `{p['id']}.yaml` del catálogo no se puede usar: {p['error']}", icon="⚠️")
        continue

    with st.container(border=True):
        st.markdown(f"**{p['nombre']}** &nbsp; `{p['id']}`")
        if p.get("descripcion"):
            st.caption(p["descripcion"])
        datos = [
            f"Estrategia: {p.get('estrategia')}",
            "ejemplos por fase: " + " / ".join(str(n) for n in (p.get("ejemplos") or {}).values()),
            f"Creado: {(p.get('creado') or '')[:16].replace('T', ' ')}",
        ]
        if p.get("basado_en"):
            datos.append(f"basado en {nombres.get(p['basado_en'], p['basado_en'])}")
        datos.append(
            "lo usan las instancias: " + ", ".join(p["instancias"])
            if p["instancias"] else "ninguna instancia lo usa"
        )
        st.caption(" · ".join(datos))

        col_ver, col_base, col_bajar, col_borrar = st.columns(4)
        ver = col_ver.toggle("👁️ Ver las fases", key=f"pr_ver_{p['id']}")
        if col_base.button("📄 Usar como base", key=f"pr_base_{p['id']}", use_container_width=True):
            st.session_state["_pr_base_pendiente"] = p["id"]
            st.rerun()
        col_bajar.link_button(
            "⬇️ Bajar .yaml", f"{API_PUBLICA}/prompts/{p['id']}/yaml", use_container_width=True,
        )
        with col_borrar.popover(
            "🗑️ Borrar", use_container_width=True, disabled=bool(p["instancias"]),
            help=(
                "No se puede: lo usan las instancias " + ", ".join(p["instancias"])
                if p["instancias"] else "Borra el archivo del catálogo."
            ),
        ):
            st.warning(f"¿Borrar **{p['nombre']}**? No se puede deshacer.", icon="⚠️")
            if st.button("Sí, borrar", type="primary", key=f"pr_borrar_{p['id']}"):
                _, err = fetch(f"/prompts/{p['id']}", method="DELETE")
                st.session_state["pr_aviso"] = (
                    ("error", f"No se pudo borrar: {err}") if err
                    else ("success", f"✅ Prompt '{p['nombre']}' borrado.")
                )
                st.rerun()

        if ver:
            completo, err = fetch(f"/prompts/{p['id']}")
            if err:
                st.error(err)
            else:
                for numero, (fase, datos_fase) in enumerate(completo["fases"].items(), start=1):
                    titulo, _ = _titulo(fase, numero)
                    st.markdown(f"**{titulo}**")
                    _texto(datos_fase["consigna"])
                    if not datos_fase["ejemplos"]:
                        st.caption("Sin ejemplos (zero-shot).")
                    for n, ejemplo in enumerate(datos_fase["ejemplos"], start=1):
                        st.caption(f"Ejemplo {n}: entrada y respuesta")
                        col_e, col_r = st.columns(2)
                        with col_e:
                            _texto(ejemplo["entrada"])
                        with col_r:
                            _texto(ejemplo["respuesta"])

st.divider()

# ══════════════════════════════════════════════════════════════════════════════
# CREAR
# ══════════════════════════════════════════════════════════════════════════════
st.subheader("➕ Crear un prompt")

# "Usar como base", desde el catálogo: el punto de partida se fija antes de
# dibujar el selector, que no se puede cambiar después de creado.
pendiente = st.session_state.pop("_pr_base_pendiente", None)
if st.session_state.pop("_pr_limpiar", False):
    # Después de guardar: los widgets ya dibujados no se pueden tocar en la misma
    # ejecución, así que se limpian en la siguiente, antes de dibujarlos.
    st.session_state["pr_base"] = DE_CERO
    _cargar_en_formulario(None)
elif pendiente in nombres:
    st.session_state["pr_base"] = pendiente
    _cargar_en_formulario(pendiente)
elif "pr_nombre" not in st.session_state:
    _cargar_en_formulario(None)
if st.session_state.get("pr_base") not in [DE_CERO] + list(nombres):
    st.session_state["pr_base"] = DE_CERO

col_base, col_estrategia = st.columns(2)
col_base.selectbox(
    "Punto de partida",
    options=[DE_CERO] + list(nombres),
    format_func=lambda i: "De cero (formulario vacío)" if i == DE_CERO else f"A partir de: {nombres[i]}",
    key="pr_base",
    on_change=lambda: _cargar_en_formulario(st.session_state.get("pr_base") or None),
    help="Al cambiarlo se reemplaza todo lo que haya en el formulario, incluida la estrategia.",
)
estrategia = col_estrategia.selectbox(
    "Estrategia",
    options=list(ESTRATEGIAS),
    key="pr_estrategia",
    on_change=_al_cambiar_estrategia,
    help="La forma del proceso: qué pedidos se le hacen al LLM y en qué orden. "
         "Al cambiarla se vacían las fases, porque las de otra estrategia no encajan.",
)
if _en_simple(estrategia):
    st.info(_en_simple(estrategia), icon="💡")
with st.expander(f"📖 Cómo funciona la estrategia {estrategia}, en detalle"):
    _explicar(estrategia)

col_n, col_d = st.columns([1, 2])
nombre = col_n.text_input(
    "Nombre *", key="pr_nombre", placeholder="ej. TopicGPT con tópicos más generales",
    help="De acá sale el id del archivo. No puede repetir el de otro prompt.",
)
descripcion = col_d.text_input("Descripción", key="pr_descripcion")

for numero, (fase, variables_fase) in enumerate(ESTRATEGIAS[estrategia].items(), start=1):
    titulo, explicacion = _titulo(fase, numero)
    variables = ", ".join("{" + v + "}" for v in variables_fase)
    with st.container(border=True):
        st.markdown(f"**{titulo}** — {explicacion}")
        st.text_area(
            "Consigna *", key=f"pr_{fase}_consigna", height=260,
            help=(
                f"Tiene que incluir {variables}: se reemplazan por los datos de cada pedido."
                if variables else "Esta fase no lleva variables: ver qué va en la explicación de arriba."
            ),
        )
        if variables:
            st.caption(f"Variables obligatorias: `{variables}`")
        if FASES_INFO.get(fase, {}).get("respuesta"):
            st.caption(f"Tiene que pedir esta respuesta (JSON): `{FASES_INFO[fase]['respuesta']}`")

        n_ejemplos = st.session_state.get(f"pr_{fase}_n", 0)
        st.caption(
            "Sin ejemplos: zero-shot." if n_ejemplos == 0
            else f"{n_ejemplos} ejemplo(s): se le muestran al LLM después de la consigna."
        )
        for i in range(n_ejemplos):
            col_e, col_r, col_x = st.columns([10, 10, 1], vertical_alignment="center")
            col_e.text_area(f"Ejemplo {i + 1}: entrada", key=f"pr_{fase}_ej{i}_entrada", height=130)
            col_r.text_area(
                f"Ejemplo {i + 1}: respuesta (JSON)", key=f"pr_{fase}_ej{i}_respuesta", height=130,
                help="La respuesta correcta al ejemplo. Tiene que ser JSON válido.",
            )
            # Sin `help`: con tooltip el botón pierde el estilo común (queda blanco).
            col_x.button("🗑️", key=f"pr_{fase}_quitar_{i}", on_click=_quitar_ejemplo, args=(fase, i))
        st.button(
            "➕ Agregar ejemplo", key=f"pr_{fase}_agregar",
            on_click=_agregar_ejemplo, args=(fase,),
        )

if st.button("💾 Guardar prompt", type="primary", use_container_width=True):
    fases = {}
    for fase in ESTRATEGIAS[estrategia]:
        ejemplos = []
        for i in range(st.session_state.get(f"pr_{fase}_n", 0)):
            entrada = st.session_state.get(f"pr_{fase}_ej{i}_entrada", "")
            respuesta = st.session_state.get(f"pr_{fase}_ej{i}_respuesta", "")
            # Uno a medio completar va igual, para que la validación avise qué
            # falta; uno totalmente vacío se descarta.
            if entrada.strip() or respuesta.strip():
                ejemplos.append({"entrada": entrada, "respuesta": respuesta})
        fases[fase] = {"consigna": st.session_state.get(f"pr_{fase}_consigna", ""), "ejemplos": ejemplos}
    payload = {
        "nombre": nombre,
        "estrategia": estrategia,
        "descripcion": descripcion,
        "basado_en": st.session_state.get("pr_base") or None,
        "fases": fases,
    }
    with st.spinner("Guardando..."):
        creado, err = fetch("/prompts", method="POST", payload=payload)
    if err:
        st.error(f"No se guardó: {err}")
    else:
        st.session_state["pr_aviso"] = ("success", f"✅ Prompt '{nombre}' creado (id `{creado['id']}`).")
        st.session_state["_pr_limpiar"] = True
        st.rerun()

st.divider()

# ══════════════════════════════════════════════════════════════════════════════
# IMPORTAR
# ══════════════════════════════════════════════════════════════════════════════
st.subheader("📥 Importar un .yaml")
st.caption(
    "El que bajaste con «⬇️ Bajar .yaml» en otra PC. Se crea con el nombre que trae el "
    "archivo, que no puede repetir el de un prompt de acá."
)
# El uploader no se puede vaciar a mano: después de importar se le cambia la key.
n_import = st.session_state.get("pr_importados", 0)
archivo = st.file_uploader("Archivo del prompt", type=["yaml", "yml"], key=f"pr_importar_{n_import}")
if st.button("📥 Importar", disabled=archivo is None, use_container_width=True):
    with st.spinner("Importando..."):
        resultado, err = subir_archivo("/prompts/importar", "archivo", archivo.name, archivo.getvalue())
    if err:
        st.error(f"No se importó: {err}")
    else:
        st.session_state["pr_aviso"] = ("success", f"✅ {resultado['mensaje']}.")
        st.session_state["pr_importados"] = n_import + 1
        st.rerun()
