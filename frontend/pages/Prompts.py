"""
Página: Prompts del modelo LLM (ver backend/lib/prompts_llm/README.md).

Las estrategias, sus fases y sus variables vienen de la API
(`/prompt-variables`): una estrategia nueva aparece acá sin tocar esta página.
"""

import os
import sys

import streamlit as st

# Asegurar que components/ esté en el path cuando se corre desde pages/
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from components.api import API_PUBLICA, fetch, subir_archivo
from components.sidebar import render_sidebar
from components.ui import flujo

st.set_page_config(
    page_title="Prompts · ReTópico",
    page_icon="static/retopico_icono.svg",
    layout="wide",
    initial_sidebar_state="expanded",
)

render_sidebar()

st.title("Prompts")
st.caption(
    "Lo que el modelo LLM le pide al lenguaje. Cada prompt es para una estrategia (la "
    "forma del proceso) y trae, por cada fase, una consigna y de 0 a N ejemplos. Una "
    "instancia del modelo elige uno de estos prompts. Los prompts no se editan: para "
    "cambiar uno, creá otro a partir de él. Para compartirlos, bajá el .yaml y que lo "
    "importen en la otra PC."
)

aviso = st.session_state.pop("pr_aviso", None)
if aviso:
    if aviso[0] == "error":
        st.error(aviso[1], icon=":material/error:")
    else:
        st.success(aviso[1], icon=":material/check_circle:")

formato, err_formato = fetch("/prompt-variables")
prompts, err_prompts = fetch("/prompts")
if err_formato or err_prompts:
    st.error(f"No se pudo cargar el catálogo de prompts: {err_formato or err_prompts}")
    st.stop()

ESTRATEGIAS = formato["estrategias"]  # {estrategia: {fase: variables}}, en orden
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


def _camino(fases: list[str], lugar: str) -> None:
    """Las fases de una estrategia como diagrama, en violeta (el color del
    modelo). Lo que hace cada una, en el tooltip."""
    flujo([{"numero": n, "nombre": FASES_INFO.get(fase, {}).get("nombre", fase),
            "ayuda": FASES_INFO.get(fase, {}).get("que_hace")}
           for n, fase in enumerate(fases, start=1)], lugar, "violet")


def _explicar(estrategia: str, lugar: str) -> None:
    """El detalle de una estrategia: el camino de sus fases, sus pasos, qué
    pedidos hace y cuándo conviene. `lugar` distingue las keys del diagrama."""
    info = EXPLICACIONES.get(estrategia)
    if not info:
        st.caption("Esta estrategia no tiene explicación cargada en lib/prompts_llm.")
        return
    st.markdown(info["resumen"])
    _camino(list(ESTRATEGIAS[estrategia]), lugar)
    st.space("small")
    st.markdown("\n".join(f"{n}. {paso}" for n, paso in enumerate(info["pasos"], start=1)))
    col_pedidos, col_cuando = st.columns(2)
    with col_pedidos.container(border=True, height="stretch"):
        st.markdown(":violet[:material/forum:] **Pedidos al LLM**")
        st.markdown(f"{info['pedidos']}.")
    with col_cuando.container(border=True, height="stretch"):
        st.markdown(":violet[:material/lightbulb:] **Cuándo conviene**")
        st.markdown(info["cuando"])


def _texto(contenido: str) -> None:
    # Como código: respeta los saltos de línea, no interpreta Markdown (las
    # consignas traen llaves y asteriscos) y se copia con un clic.
    st.code(contenido, language="text", wrap_lines=True)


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


with st.expander("¿Qué es una estrategia? Cómo funciona cada una", icon=":material/menu_book:"):
    # Lo general en dos tarjetas; cada estrategia, en su pestaña.
    col_simple, col_detalle = st.columns(2)
    col_simple.container(border=True, height="stretch").markdown(
        ":violet[:material/lightbulb:] **En simple**\n\n"
        "El modelo LLM encuentra los temas de los mensajes haciéndole "
        "preguntas a un modelo de lenguaje (algo como ChatGPT, pero corriendo en esta "
        "máquina o en el cluster). La **estrategia** es el plan de preguntas: qué le "
        "pregunta, en qué orden y con cuántos mensajes a la vez. El **prompt** es cómo se "
        "formula cada una de esas preguntas, con las palabras exactas."
    )
    col_detalle.container(border=True, height="stretch").markdown(
        ":violet[:material/description:] **En detalle**\n\n"
        "La estrategia define qué pedidos se le hacen al LLM y en qué "
        "orden. Un prompt es para una estrategia y trae una consigna por cada una de sus "
        "fases; la instancia del modelo usa la estrategia del prompt que elige. Los "
        "parámetros de la instancia (`sample_size`, `lote_descubrimiento`, "
        "`lote_asignacion`, `num_topics`) deciden cuántos mensajes entran en cada pedido."
    )
    st.space("small")
    for tab, nombre_estrategia in zip(st.tabs(list(ESTRATEGIAS)), ESTRATEGIAS):
        with tab:
            if _en_simple(nombre_estrategia):
                st.info(_en_simple(nombre_estrategia), icon=":material/lightbulb:")
            _explicar(nombre_estrategia, f"estr_{nombre_estrategia}")

st.subheader(":violet[:material/library_books:] Catálogo")

if not prompts:
    st.info(
        "El catálogo está vacío. Creá un prompt más abajo o importá un `.yaml` que te "
        "hayan pasado.",
        icon=":material/inbox:",
    )

for p in prompts:
    if "error" in p:
        st.warning(f"El archivo `{p['id']}.yaml` del catálogo no se puede usar: {p['error']}",
                   icon=":material/warning:")
        continue

    # `tarjeta_`: entra y se levanta como las demás (ver MOVIMIENTO_CSS).
    with st.container(border=True, key=f"tarjeta_prompt_{p['id']}"):
        st.markdown(f"**{p['nombre']}** :violet-badge[{p.get('estrategia')}] :gray[`{p['id']}`]")
        if p.get("descripcion"):
            st.caption(p["descripcion"])
        ejemplos = " / ".join(str(n) for n in (p.get("ejemplos") or {}).values())
        datos = [
            f":gray-badge[:material/school: ejemplos por fase: {ejemplos}]",
            # Sin :gray[]: el ":" de la hora corta la directiva de color. El
            # renglón entero va como caption, que ya es gris.
            f"creado el {(p.get('creado') or '')[:16].replace('T', ' ')}",
        ]
        if p.get("basado_en"):
            datos.append(f"basado en **{nombres.get(p['basado_en'], p['basado_en'])}**")
        datos.append(
            f":blue-badge[:material/deployed_code: lo usa{'n' if len(p['instancias']) > 1 else ''} "
            f"{', '.join(p['instancias'])}]"
            if p["instancias"] else ":gray-badge[ninguna instancia lo usa]"
        )
        st.caption(" ".join(datos))

        col_ver, col_base, col_bajar, col_borrar = st.columns(4)
        ver = col_ver.toggle("Ver las fases", key=f"pr_ver_{p['id']}")
        if col_base.button("Usar como base", icon=":material/content_copy:", key=f"pr_base_{p['id']}",
                           width="stretch"):
            st.session_state["_pr_base_pendiente"] = p["id"]
            st.rerun()
        col_bajar.link_button(
            "Bajar .yaml", f"{API_PUBLICA}/prompts/{p['id']}/yaml", icon=":material/download:",
            width="stretch",
        )
        with col_borrar.popover(
            "Borrar", icon=":material/delete:", width="stretch", disabled=bool(p["instancias"]),
            help=(
                "No se puede: lo usan las instancias " + ", ".join(p["instancias"])
                if p["instancias"] else "Borra el archivo del catálogo."
            ),
        ):
            st.warning(f"¿Borrar **{p['nombre']}**? No se puede deshacer.", icon=":material/warning:")
            if st.button("Sí, borrar", type="primary", key=f"pr_borrar_{p['id']}"):
                _, err = fetch(f"/prompts/{p['id']}", method="DELETE")
                st.session_state["pr_aviso"] = (
                    ("error", f"No se pudo borrar: {err}") if err
                    else ("success", f"Prompt '{p['nombre']}' borrado.")
                )
                st.rerun()

        if ver:
            completo, err = fetch(f"/prompts/{p['id']}")
            if err:
                st.error(err)
            else:
                _camino(list(completo["fases"]), f"pr_{p['id']}")
                st.space("small")
                for numero, (fase, datos_fase) in enumerate(completo["fases"].items(), start=1):
                    titulo, _ = _titulo(fase, numero)
                    st.markdown(f":violet-badge[{titulo}]")
                    _texto(datos_fase["consigna"])
                    if not datos_fase["ejemplos"]:
                        st.caption("Sin ejemplos (zero-shot).")
                    for n, ejemplo in enumerate(datos_fase["ejemplos"], start=1):
                        col_e, col_r = st.columns(2)
                        col_e.caption(f"Ejemplo {n} · entrada")
                        col_r.caption(f"Ejemplo {n} · respuesta")
                        with col_e:
                            _texto(ejemplo["entrada"])
                        with col_r:
                            _texto(ejemplo["respuesta"])

st.space("small")
st.subheader(":violet[:material/add:] Crear un prompt")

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
    st.info(_en_simple(estrategia), icon=":material/lightbulb:")
with st.expander(f"Cómo funciona la estrategia {estrategia}, en detalle", icon=":material/menu_book:"):
    _explicar(estrategia, "crear")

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
        st.markdown(f":violet-badge[{titulo}] {explicacion}")
        consigna = st.text_area(
            "Consigna *", key=f"pr_{fase}_consigna", height=260,
            help=(
                f"Tiene que incluir {variables}: se reemplazan por los datos de cada pedido."
                if variables else "Esta fase no lleva variables: ver qué va en la explicación de arriba."
            ),
        )
        if variables_fase:
            # Cada variable en verde si la consigna ya la tiene, en ámbar si falta
            # (se actualiza al salir del campo). La cuenta en la key: cuando una
            # pasa a verde, el renglón da un salto (ver MOVIMIENTO_CSS).
            presentes = [v for v in variables_fase if "{" + v + "}" in (consigna or "")]
            marcas = " ".join(
                f":green-badge[:material/check: {{{v}}}]" if v in presentes
                else f":orange-badge[:material/close: {{{v}}}]"
                for v in variables_fase
            )
            st.container(key=f"conteo_v_{fase}_{len(presentes)}").markdown(
                f"**Variables obligatorias** {marcas}",
                help="Se ponen en verde cuando la consigna las incluye: al salir del campo, "
                     "o con Ctrl+Enter.")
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
            col_x.button("", icon=":material/delete:", key=f"pr_{fase}_quitar_{i}",
                         on_click=_quitar_ejemplo, args=(fase, i))
        st.button(
            "Agregar ejemplo", icon=":material/add:", key=f"pr_{fase}_agregar",
            on_click=_agregar_ejemplo, args=(fase,),
        )

if st.button("Guardar prompt", icon=":material/save:", type="primary", width="stretch"):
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
    with st.spinner("Guardando…"):
        creado, err = fetch("/prompts", method="POST", payload=payload)
    if err:
        st.error(f"No se guardó: {err}")
    else:
        st.session_state["pr_aviso"] = ("success", f"Prompt '{nombre}' creado (id `{creado['id']}`).")
        st.session_state["_pr_limpiar"] = True
        st.rerun()

st.space("small")
st.subheader(":violet[:material/upload:] Importar un .yaml")
st.caption(
    "El que bajaste con «Bajar .yaml» en otra PC. Se crea con el nombre que trae el "
    "archivo, que no puede repetir el de un prompt de acá."
)
# El uploader no se puede vaciar a mano: después de importar se le cambia la key.
n_import = st.session_state.get("pr_importados", 0)
archivo = st.file_uploader("Archivo del prompt", type=["yaml", "yml"], key=f"pr_importar_{n_import}")
if st.button("Importar", icon=":material/upload:", disabled=archivo is None, width="stretch"):
    with st.spinner("Importando…"):
        resultado, err = subir_archivo("/prompts/importar", "archivo", archivo.name, archivo.getvalue())
    if err:
        st.error(f"No se importó: {err}")
    else:
        st.session_state["pr_aviso"] = ("success", f"{resultado['mensaje']}.")
        st.session_state["pr_importados"] = n_import + 1
        st.rerun()
