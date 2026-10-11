"""
Estrategia "TopicGPT con refinamiento"
======================================
TopicGPT (descubrimiento, consolidación y asignación) más el paso de
refinamiento del paper, que la estrategia `topicgpt` saltea:

4. **Refinamiento** (`fit`): un pedido con cada tópico y cuántos mensajes
   quedaron en él, más hasta `MAX_OTROS` mensajes de "Otros". El LLM devuelve
   la lista nueva (como máximo `num_topics`) y, en cada tópico, qué tópicos
   anteriores reemplaza (``"reemplaza": [...]``): así se fusionan tópicos casi
   vacíos o repetidos y se crean los que faltan para cubrir "Otros".
5. **Reasignación** (`fit`): los mensajes de un tópico que se fusionó pasan al
   nuevo sin preguntar; los de "Otros" y los de tópicos que desaparecieron se
   vuelven a asignar con la lista nueva.

Si el refinamiento no devuelve nada usable, se queda con el resultado de
TopicGPT y lo avisa en el log: el run no falla por un paso opcional.
"""

from __future__ import annotations

import random
from collections import Counter
from typing import TYPE_CHECKING, Any

import numpy as np
from numpy.typing import NDArray

from lib import prompts_llm

from .comun import assign, clean_topics, keys_from_matrix, reuse_fit, topics_from
from .topicgpt import TopicGPT

if TYPE_CHECKING:
    from ..llm import LLMTopicModel

# Mensajes de "Otros" que se le muestran al LLM en el refinamiento.
MAX_OTROS = 30


class TopicGPTConRefinamiento(TopicGPT):
    nombre = "topicgpt_con_refinamiento"

    def __init__(self) -> None:
        self._ultimo_fit: tuple[tuple[str, ...], list[str | None]] | None = None

    def fit(self, modelo: LLMTopicModel, textos: list[str], **kwargs: Any) -> None:
        super().fit(modelo, textos)  # descubrimiento + consolidación
        keys = keys_from_matrix(modelo, assign(modelo, textos))
        before = [t["name"] for t in modelo.topics_]

        refined = self._refine(modelo, textos, keys)
        if refined is None:
            modelo._log.warning(
                "llm_refine_skipped",
                detail="El refinamiento no devolvió una lista válida: queda el resultado de TopicGPT.",
            )
        else:
            topics, old_to_new = refined
            modelo.topics_ = topics
            pending = [i for i, key in enumerate(keys)
                       if (textos[i] and textos[i].strip()) and old_to_new.get(key) is None]
            for i, key in enumerate(keys):
                keys[i] = old_to_new.get(key)
            modelo._log.info(
                "llm_refine_done", topics=len(topics), names=[t["name"] for t in topics],
                reassign=len(pending),
            )
            if pending:
                reassigned = keys_from_matrix(modelo, assign(modelo, [textos[i] for i in pending]))
                for i, key in zip(pending, reassigned):
                    keys[i] = key

        modelo.estado_ = {**modelo.estado_, "antes_del_refinamiento": before}
        self._ultimo_fit = (tuple(textos), keys)

    def transform(self, modelo: LLMTopicModel, textos: list[str], **kwargs: Any) -> NDArray[np.floating]:
        reused = reuse_fit(modelo, self._ultimo_fit, textos)
        return reused if reused is not None else assign(modelo, textos)

    @staticmethod
    def _refine(
        modelo: LLMTopicModel, textos: list[str], keys: list[str | None],
    ) -> tuple[list[dict[str, Any]], dict[str | None, str]] | None:
        """La lista refinada y {clave de un tópico anterior -> clave del nuevo}.
        Los tópicos anteriores que no aparecen en el mapa desaparecieron."""
        instruction, examples = modelo._phase("refinamiento")
        with_content = [i for i, t in enumerate(textos) if t and t.strip()]
        counts = Counter(keys[i] for i in with_content)
        others = [textos[i] for i in with_content if keys[i] is None]
        sample = random.Random(modelo.seed).sample(others, min(MAX_OTROS, len(others)))

        prompt = prompts_llm.renderizar(
            instruction,
            temas="\n".join(
                f"- {t['name']} ({counts.get(t['name'].casefold(), 0)} mensajes): {t['description']}"
                for t in modelo.topics_
            ),
            otros_ejemplos=modelo._format_messages(sample) or "(ninguno)",
            k=modelo.num_topics,
        )
        old_keys = {t["name"].casefold() for t in modelo.topics_}
        for _attempt in range(2):
            raw_topics = topics_from(modelo._ask_json(prompt, examples))
            if not isinstance(raw_topics, list):
                continue
            topics = clean_topics(raw_topics, limit=modelo.num_topics)
            if not topics:
                continue
            kept = {t["name"].casefold() for t in topics}
            old_to_new: dict[str | None, str] = {}
            for raw in raw_topics:
                if not isinstance(raw, dict):
                    continue
                new_key = str(raw.get("name") or "").strip().casefold()
                if new_key not in kept:
                    continue
                if new_key in old_keys:
                    old_to_new.setdefault(new_key, new_key)  # se mantiene
                for old in raw.get("reemplaza") or []:
                    old_key = str(old or "").strip().casefold()
                    if old_key in old_keys:
                        old_to_new.setdefault(old_key, new_key)
            return topics, old_to_new
        return None
