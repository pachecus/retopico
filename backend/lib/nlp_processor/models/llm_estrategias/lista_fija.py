"""
Estrategia "lista fija": no descubre. La lista de tópicos está escrita en el
prompt (fase `temas`) y el LLM sólo clasifica cada mensaje en uno o en "Otros".
Entrenar no le pregunta nada al LLM.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import numpy as np
from numpy.typing import NDArray

from lib import prompts_llm

from .base import Estrategia
from .comun import assign, clean_topics

if TYPE_CHECKING:
    from ..llm import LLMTopicModel


class ListaFija(Estrategia):
    nombre = "lista_fija"

    def describir(self, modelo: LLMTopicModel) -> dict[str, Any]:
        return {"temas": len(prompts_llm.parsear_temas(modelo.prompt["fases"]["temas"]["consigna"]))}

    def fit(self, modelo: LLMTopicModel, textos: list[str], **kwargs: Any) -> None:
        temas = prompts_llm.parsear_temas(modelo.prompt["fases"]["temas"]["consigna"])
        # Sin repetidos y sin un tema llamado "Otros": ese lo agrega siempre el modelo.
        modelo.topics_ = clean_topics([{**tema, "keywords": []} for tema in temas])
        modelo.estado_ = {}
        modelo._log.info("llm_lista_fija", topics=len(temas))

    def transform(self, modelo: LLMTopicModel, textos: list[str], **kwargs: Any) -> NDArray[np.floating]:
        return assign(modelo, textos)
