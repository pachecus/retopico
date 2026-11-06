"""
Estrategia "TopicGPT con refinamiento": TopicGPT más el paso de refinamiento del
paper. Después de asignar, el LLM ve cuántos mensajes quedaron en cada tópico y
hasta `MAX_OTROS` de "Otros", y devuelve la lista nueva diciendo qué tópicos
anteriores reemplaza cada uno. Los mensajes de un tópico fusionado pasan al
nuevo sin preguntar; los de "Otros" y los de tópicos que desaparecieron se
reasignan.

Si el refinamiento no devuelve nada usable queda el resultado de TopicGPT, con
un aviso en el log: el run no falla por un paso opcional.
"""

from __future__ import annotations

import random
from collections import Counter
from typing import TYPE_CHECKING, Any

import numpy as np
from numpy.typing import NDArray

from lib import prompts_llm

from .comun import (
    assign, clean_topics, keys_from_matrix, resolve_reference, reuse_fit, set_keywords,
    textual_keywords, topics_from,
)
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

        others_text = modelo._format_messages(sample) or "(ninguno)"
        prompt = prompts_llm.renderizar(
            instruction,
            temas="\n".join(
                f"- {t['name']} ({counts.get(t['name'].casefold(), 0)} mensajes): {t['description']}"
                for t in modelo.topics_
            ),
            otros_ejemplos=others_text,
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
                    # Puede venir como se mostró: "Fútbol (40 mensajes)".
                    old_key = resolve_reference(old, old_keys)
                    if old_key is not None:
                        old_to_new.setdefault(old_key, new_key)
            TopicGPTConRefinamiento._inherit_keywords(modelo.topics_, topics, old_to_new, others_text)
            return topics, old_to_new
        return None

    @staticmethod
    def _inherit_keywords(
        old_topics: list[dict[str, Any]],
        topics: list[dict[str, Any]],
        old_to_new: dict[str | None, str],
        others_text: str,
    ) -> None:
        """Si los tópicos anteriores tienen palabras sacadas de los mensajes (con
        `keyword_weights`), los refinados no se quedan con las que escribe el LLM:
        uno que mantiene o fusiona tópicos anteriores suma las palabras de ellos,
        y uno nuevo se queda con las suyas que aparecen en los mensajes de "Otros"
        que vio. Si no las tienen (un prompt que no las pide), no se toca nada.

        Un tópico anterior sin pesos (la consolidación no supo de qué candidatos
        salía) no aporta palabras: si sólo viene de tópicos así, se queda con las
        que escribe el LLM, como le pasaba a ese tópico antes de refinar.
        """
        if not any("keyword_weights" in t for t in old_topics):
            return
        sources: dict[str, Counter] = {}
        inherited: set[str] = set()
        for old in old_topics:
            new_key = old_to_new.get(old["name"].casefold())
            if new_key is None:
                continue
            inherited.add(new_key)
            if "keyword_weights" in old:
                sources.setdefault(new_key, Counter()).update(
                    dict(zip(old["keywords"], old["keyword_weights"]))
                )
        for topic in topics:
            key = topic["name"].casefold()
            if key in sources:
                set_keywords(topic, sources[key])
            elif key not in inherited:
                words, _ = textual_keywords(topic["keywords"], others_text)
                set_keywords(topic, Counter(words))
