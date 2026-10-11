"""
Estrategias del modelo LLM
==========================
Cada estrategia es una forma de descubrir tópicos y asignar mensajes con un LLM
(ver `base.py`). El prompt elige la suya con `estrategia:`; el contrato de cada
una (fases y variables) está en `lib/prompts_llm.ESTRATEGIAS`, y su lógica acá.
"""

from __future__ import annotations

from .agrupar_y_nombrar import AgruparYNombrar
from .base import Estrategia
from .etiquetar_y_agrupar import EtiquetarYAgrupar
from .lista_fija import ListaFija
from .topicgpt import TopicGPT
from .topicgpt_con_refinamiento import TopicGPTConRefinamiento
from .una_pasada import UnaPasada

ESTRATEGIAS: dict[str, type[Estrategia]] = {
    TopicGPT.nombre: TopicGPT,
    UnaPasada.nombre: UnaPasada,
    EtiquetarYAgrupar.nombre: EtiquetarYAgrupar,
    ListaFija.nombre: ListaFija,
    TopicGPTConRefinamiento.nombre: TopicGPTConRefinamiento,
    AgruparYNombrar.nombre: AgruparYNombrar,
}


def obtener(nombre: str) -> Estrategia:
    """Una instancia de la estrategia `nombre`.

    Raises:
        ValueError: Si no está implementada (aunque el prompt la valide).
    """
    try:
        return ESTRATEGIAS[nombre]()
    except KeyError:
        raise ValueError(
            f"La estrategia {nombre!r} no está implementada en el modelo. "
            f"Disponibles: {', '.join(ESTRATEGIAS)}."
        ) from None


__all__ = ["ESTRATEGIAS", "Estrategia", "obtener"]
