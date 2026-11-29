"""Componente compartido: filtro por idioma detectado y confianza.

Lo usan Mensajes (muestreo y estadísticas) y Tareas (el scope de un run), así
que se define una sola vez: si las dos páginas traducen el slider distinto, el
conteo de una tarea deja de coincidir con lo que se ve en el muestreo.
"""

import streamlit as st

from components.api import fetch


@st.cache_data(ttl=300, show_spinner=False)
def cargar_idiomas():
    """Catálogo de idiomas detectados, para el multiselect de filtro.

    TTL largo a propósito: la lista de idiomas presentes en el corpus cambia
    cuando aparece uno nuevo, o sea casi nunca, y esto se pide en cada rerun de
    Streamlit (que son muchos: uno por cada vez que el usuario toca cualquier
    widget de la página).

    Devuelve `(idiomas, centinela_sin_detectar)`. El centinela lo manda la API
    en vez de estar escrito acá para que haya un solo lugar donde vive ese
    valor.
    """
    data, err = fetch("/mensajes/idiomas")
    if err or not data:
        return [], "sin_detectar"
    return data.get("idiomas", []), data.get("sin_detectar", "sin_detectar")


# Rango completo = sin filtro. La distinción importa y no es cosmética: mandar
# `prob_min=0.0` NO es lo mismo que no mandar nada, porque una probabilidad NULL
# no cumple `>= 0.0` y esos mensajes quedarían afuera sin que nadie lo haya
# pedido.
RANGO_PROB_COMPLETO = (0.0, 1.0)


def params_de_probabilidad(rango: tuple[float, float]) -> dict:
    """Traduce el slider de confianza a parámetros de la API."""
    if rango == RANGO_PROB_COMPLETO:
        return {}
    return {"prob_min": rango[0], "prob_max": rango[1]}


def aviso_filtro_incompatible(idiomas_sel, centinela, rango_prob) -> None:
    """Avisa por la única combinación de filtros que siempre da cero.

    Un mensaje sin idioma detectado tampoco tiene confianza guardada, y NULL no
    entra en ningún rango. Pedir las dos cosas juntas devuelve una tabla vacía
    que se lee como "no hay datos" cuando en realidad es "esto no puede
    existir".
    """
    if centinela in idiomas_sel and rango_prob != RANGO_PROB_COMPLETO:
        st.warning(
            "«Sin detectar» y un rango de confianza no se pueden cumplir a la "
            "vez: un mensaje sin idioma tampoco tiene probabilidad. Sacá uno de "
            "los dos filtros.",
            icon=":material/warning:",
        )
