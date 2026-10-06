"""
Página: Prompts del modelo LLM.

Un prompt es el juego de consignas que el modelo LLM (TopicGPT) le pasa al
lenguaje en sus tres fases: descubrimiento, consolidación y asignación. Vive en
un archivo YAML del catálogo `backend/lib/prompts_llm/catalogo`, que no está en
git: los prompts se comparten bajando el `.yaml` e importándolo en otra PC.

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

TITULOS_FASE = {
    "descubrimiento": ("1. Descubrimiento", "El LLM lee lotes de mensajes y propone tópicos."),
    "consolidacion": ("2. Consolidación", "Une los tópicos candidatos en como máximo K finales."),
    "asignacion": ("3. Asignación", "Clasifica cada mensaje en un tópico final o en «Otros»."),
}
# Hasta que el formulario permita elegirla, los prompts nuevos son de TopicGPT.
ESTRATEGIA = "topicgpt"

st.title("📝 Prompts del modelo LLM")
st.markdown(
    "Las consignas que el modelo **LLM** le pasa al lenguaje en sus tres fases. Una "
    "instancia del modelo elige uno de estos prompts. Los prompts **no se editan**: "
    "para cambiar uno, creá otro a partir de él. Para compartirlos, bajá el `.yaml` y "
    "que lo importen en la otra PC."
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

validos = [p for p in prompts if "error" not in p]
nombres = {p["id"]: p["nombre"] for p in validos}
FASES = formato["estrategias"][ESTRATEGIA]  # {fase: variables}, en orden


def _texto(contenido: str) -> None:
    # En una sola línea: una línea en blanco cortaría el bloque HTML y Markdown
    # procesaría el resto del texto como párrafos.
    cuerpo = html.escape(contenido).replace("\n", "<br>")
    st.markdown(f'<div class="prompt-texto">{cuerpo}</div>', unsafe_allow_html=True)


def _cargar_en_formulario(id_base: str | None) -> None:
    """Llena el formulario de creación: vacío, o con el contenido de otro prompt."""
    base = {}
    if id_base:
        base, err = fetch(f"/prompts/{id_base}")
        if err:
            st.session_state["pr_aviso"] = ("error", f"No se pudo leer el prompt: {err}")
            return
    st.session_state["pr_nombre"] = ""
    st.session_state["pr_descripcion"] = base.get("descripcion") or ""
    for fase in FASES:
        datos = (base.get("fases") or {}).get(fase) or {}
        ejemplo = (datos.get("ejemplos") or [{}])[0]
        st.session_state[f"pr_{fase}_consigna"] = datos.get("consigna") or ""
        st.session_state[f"pr_{fase}_entrada"] = ejemplo.get("entrada") or ""
        st.session_state[f"pr_{fase}_respuesta"] = ejemplo.get("respuesta") or ""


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
                for fase, datos_fase in completo["fases"].items():
                    titulo, _ = TITULOS_FASE.get(fase, (fase, ""))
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

# "Crear otro a partir de este", desde el catálogo: el punto de partida se fija
# antes de dibujar el selector, que no se puede cambiar después de creado.
pendiente = st.session_state.pop("_pr_base_pendiente", None)
if st.session_state.pop("_pr_limpiar", False):
    # Después de guardar: los widgets ya dibujados no se pueden tocar en la misma
    # ejecución, así que se limpian en la siguiente, antes de dibujarlos.
    st.session_state["pr_base"] = None
    _cargar_en_formulario(None)
elif pendiente in nombres:
    st.session_state["pr_base"] = pendiente
    _cargar_en_formulario(pendiente)
elif "pr_nombre" not in st.session_state:
    _cargar_en_formulario(None)
if st.session_state.get("pr_base") not in [None] + list(nombres):
    st.session_state["pr_base"] = None

st.selectbox(
    "Punto de partida",
    options=[None] + list(nombres),
    format_func=lambda i: "De cero (formulario vacío)" if i is None else f"A partir de: {nombres[i]}",
    key="pr_base",
    on_change=lambda: _cargar_en_formulario(st.session_state.get("pr_base")),
    help="Al cambiarlo se reemplaza todo lo que haya en el formulario.",
)

col_n, col_d = st.columns([1, 2])
nombre = col_n.text_input(
    "Nombre *", key="pr_nombre", placeholder="ej. TopicGPT con tópicos más generales",
    help="De acá sale el id del archivo. No puede repetir el de otro prompt.",
)
descripcion = col_d.text_input("Descripción", key="pr_descripcion")

for fase, variables_fase in FASES.items():
    titulo, explicacion = TITULOS_FASE.get(fase, (fase, ""))
    variables = ", ".join("{" + v + "}" for v in variables_fase)
    st.markdown(f"**{titulo}** — {explicacion}")
    st.text_area(
        "Consigna *", key=f"pr_{fase}_consigna", height=260,
        help=f"Tiene que incluir {variables}: se reemplazan por los datos de cada pedido.",
    )
    st.caption(f"Variables obligatorias: `{variables}`")
    col_e, col_r = st.columns(2)
    col_e.text_area(
        "Ejemplo: entrada", key=f"pr_{fase}_entrada", height=150,
        help="Opcional: un caso resuelto que se le muestra al LLM después de la consigna. "
             "Vacío es zero-shot.",
    )
    col_r.text_area(
        "Ejemplo: respuesta (JSON)", key=f"pr_{fase}_respuesta", height=150,
        help="La respuesta correcta al ejemplo. Tiene que ser JSON válido.",
    )

if st.button("💾 Guardar prompt", type="primary", use_container_width=True):
    fases = {}
    for fase in FASES:
        entrada = st.session_state.get(f"pr_{fase}_entrada", "")
        respuesta = st.session_state.get(f"pr_{fase}_respuesta", "")
        fases[fase] = {
            "consigna": st.session_state.get(f"pr_{fase}_consigna", ""),
            # Con uno de los dos campos completo va igual, para que la validación
            # avise qué falta en vez de descartarlo callado.
            "ejemplos": [{"entrada": entrada, "respuesta": respuesta}] if entrada.strip() or respuesta.strip() else [],
        }
    payload = {
        "nombre": nombre,
        "estrategia": ESTRATEGIA,
        "descripcion": descripcion,
        "basado_en": st.session_state.get("pr_base"),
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
