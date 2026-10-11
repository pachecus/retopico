"""
Estrategia "lista fija"
=======================
No descubre tópicos: la lista está escrita en el prompt (fase `temas`, un tema
por línea, «Nombre: descripción»), y el LLM sólo clasifica cada mensaje en uno
de ellos o en "Otros" (fase `asignacion`, como en TopicGPT).

Entrenar no le pregunta nada al LLM: sólo lee la lista. Sirve como línea de
base (qué tan bien clasifica el modelo sin tener que inventar los temas) y
cuando los temas ya están definidos.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import numpy as np
from numpy.typing import NDArray

from lib import prompts_llm

from .base import Estrategia
from .comun import assign

if TYPE_CHECKING:
    from ..llm import LLMTopicModel


class ListaFija(Estrategia):
    nombre = "lista_fija"

    def describir(self, modelo: LLMTopicModel) -> dict[str, Any]:
        return {"temas": len(prompts_llm.parsear_temas(modelo.prompt["fases"]["temas"]["consigna"]))}

    def fit(self, modelo: LLMTopicModel, textos: list[str], **kwargs: Any) -> None:
        temas = prompts_llm.parsear_temas(modelo.prompt["fases"]["temas"]["consigna"])
        modelo.topics_ = [{**tema, "keywords": []} for tema in temas]
        modelo.estado_ = {}
        modelo._log.info("llm_lista_fija", topics=len(temas))

    def transform(self, modelo: LLMTopicModel, textos: list[str], **kwargs: Any) -> NDArray[np.floating]:
        return assign(modelo, textos)
