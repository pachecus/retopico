"""
Estrategia TopicGPT, adaptada de Pham et al. (NAACL 2024): descubre tópicos
candidatos sobre una muestra, por lotes (`fit`); los consolida en como máximo
`num_topics` con un único pedido (`fit`); y asigna cada mensaje a uno o a
"Otros" (`transform`, ver `comun.assign`).
"""

from __future__ import annotations

from collections import Counter
from typing import TYPE_CHECKING, Any

import numpy as np
from numpy.typing import NDArray

from lib import prompts_llm

from .base import Estrategia
from .comun import (
    assign, clean_topics, resolve_reference, set_keywords, textual_keywords, topics_from,
)

if TYPE_CHECKING:
    from ..llm import LLMTopicModel

# Tope de candidatos que se muestran en el prompt de descubrimiento (los más
# frecuentes). Sin tope, la lista crece con cada lote y el prompt también.
MAX_CANDIDATES_IN_PROMPT = 100


class TopicGPT(Estrategia):
    nombre = "topicgpt"

    def fit(self, modelo: LLMTopicModel, textos: list[str], **kwargs: Any) -> None:
        sample = modelo._sample(textos)
        modelo._log.info("llm_discovery_start", sample=len(sample), total_docs=len(textos))

        candidates = self._discover(modelo, sample)
        if not candidates:
            raise RuntimeError(
                "El LLM no propuso ningún tópico en la fase de descubrimiento. "
                "Revisar el log: 'llm_invalid_response'."
            )
        modelo._log.info("llm_candidates_ready", candidates=len(candidates))
        modelo.topics_, merged = self._consolidate(modelo, candidates)
        # `fusiones`: qué candidatos quedaron en cada tópico final (vacío si el
        # prompt no lo pide), para revisar la consolidación.
        modelo.estado_ = {"candidatos": candidates, "fusiones": merged}

    def transform(self, modelo: LLMTopicModel, textos: list[str], **kwargs: Any) -> NDArray[np.floating]:
        return assign(modelo, textos)

    @staticmethod
    def _discover(modelo: LLMTopicModel, sample: list[str]) -> list[dict[str, Any]]:
        """Fase 1: tópicos candidatos, ordenados de más a menos frecuentes."""
        instruction, examples = modelo._phase("descubrimiento")
        candidates: dict[str, dict[str, Any]] = {}
        failed_batches = 0
        kept_keywords = discarded_keywords = 0
        batches = modelo._batches(sample, modelo.lote_descubrimiento)

        for batch_number, batch in enumerate(batches, start=1):
            ranked = sorted(candidates.values(), key=lambda c: -c["count"])
            topics_text = "\n".join(
                f"- {c['name']}: {c['description']}"
                for c in ranked[:MAX_CANDIDATES_IN_PROMPT]
            ) or "(ninguno todavía)"

            messages_text = modelo._format_messages(batch)
            data = modelo._ask_json(prompts_llm.renderizar(
                instruction, topicos=topics_text, mensajes=messages_text,
            ), examples)
            topics = topics_from(data)
            if not isinstance(topics, list):
                failed_batches += 1
                continue

            for topic in topics:
                if not isinstance(topic, dict):
                    continue
                name = str(topic.get("name") or "").strip()
                if not name:
                    continue
                # Sólo las palabras que están en los mensajes que vio el LLM
                # (recortados como se los mostró): las demás las inventó.
                keywords, discarded = textual_keywords(topic.get("keywords"), messages_text)
                kept_keywords += len(keywords)
                discarded_keywords += discarded
                key = name.casefold()
                if key in candidates:
                    candidates[key]["count"] += 1
                    candidates[key]["keywords"].update(keywords)
                else:
                    candidates[key] = {
                        "name": name,
                        "description": str(topic.get("description") or "").strip(),
                        "count": 1,
                        # Palabra -> en cuántos lotes la dio el LLM para este candidato.
                        "keywords": Counter(keywords),
                    }

            modelo._log.info(
                "llm_discovery_progress",
                batch=batch_number,
                total_batches=len(batches),
                candidates=len(candidates),
                secs=modelo._log.segundos,
            )

        if failed_batches:
            modelo._log.warning(
                "llm_discovery_failed_batches",
                failed=failed_batches,
                total_batches=len(batches),
            )
        if kept_keywords or discarded_keywords:
            # Cuántas palabras inventó el LLM: si son muchas, la consigna no se
            # está entendiendo.
            modelo._log.info(
                "llm_discovery_keywords", kept=kept_keywords, discarded=discarded_keywords,
            )
        return sorted(candidates.values(), key=lambda c: -c["count"])

    @staticmethod
    def _consolidate(
        modelo: LLMTopicModel, candidates: list[dict[str, Any]],
    ) -> tuple[list[dict[str, Any]], dict[str, list[str]]]:
        """Fase 2: reduce los candidatos a como máximo `num_topics` tópicos.
        Devuelve los tópicos y qué candidatos unió cada uno.

        Si el LLM dice qué candidatos unió en cada tópico (`"candidatos"`), las
        palabras clave del tópico son las de esos candidatos, que salieron de los
        mensajes, y se ignoran las que escriba en `keywords`. Si no lo dice (un
        prompt anterior a esto), quedan las suyas.
        """
        instruction, examples = modelo._phase("consolidacion")
        prompt = prompts_llm.renderizar(
            instruction,
            candidatos="\n".join(
                f"- {c['name']} ({c['count']}): {c['description']}" for c in candidates
            ),
            k=modelo.num_topics,
        )

        # Un reintento: es un único pedido y sin él no hay modelo.
        for _attempt in range(2):
            topics = topics_from(modelo._ask_json(prompt, examples))
            if not isinstance(topics, list):
                continue
            final = clean_topics(topics, limit=modelo.num_topics)
            if final:
                return final, TopicGPT._keywords_from_candidates(modelo, topics, final, candidates)

        raise RuntimeError(
            "El LLM no devolvió una lista de tópicos válida en la consolidación "
            "(dos intentos). Revisar el log: 'llm_invalid_response'."
        )

    @staticmethod
    def _keywords_from_candidates(
        modelo: LLMTopicModel,
        raw_topics: list,
        final: list[dict[str, Any]],
        candidates: list[dict[str, Any]],
    ) -> dict[str, list[str]]:
        """Les pone a los tópicos de `final` las palabras de los candidatos que
        unen, sumando cuántas veces apareció cada una, y devuelve
        {nombre del tópico: nombres de sus candidatos}.

        Los candidatos de un tópico salen de su `"candidatos"` en la respuesta
        cruda (`raw_topics`) y, si no trae ninguno reconocible, del candidato que
        se llama igual que el tópico. Si tampoco hay, o esos candidatos no tienen
        palabras, el tópico se queda con las del LLM y no figura en lo devuelto.
        """
        by_key = {c["name"].casefold(): c for c in candidates}
        known = set(by_key)
        # La primera aparición de cada nombre, que es la que conserva clean_topics.
        raw_by_key: dict[str, dict] = {}
        for raw in raw_topics:
            if isinstance(raw, dict):
                raw_by_key.setdefault(str(raw.get("name") or "").strip().casefold(), raw)

        merged: dict[str, list[str]] = {}
        without_candidates = []
        for topic in final:
            key = topic["name"].casefold()
            references = raw_by_key.get(key, {}).get("candidatos")
            sources = [
                resolved for ref in (references if isinstance(references, list) else [])
                if (resolved := resolve_reference(ref, known)) is not None
            ]
            if not sources and key in known:
                sources = [key]
            sources = list(dict.fromkeys(sources))
            counts = sum((Counter(by_key[s]["keywords"]) for s in sources), Counter())
            # Sin palabras (un descubrimiento que no las pide) quedan las del LLM.
            if not counts:
                without_candidates.append(topic["name"])
                continue
            merged[topic["name"]] = [by_key[s]["name"] for s in sources]
            set_keywords(topic, counts)

        if merged and without_candidates:
            modelo._log.warning(
                "llm_consolidation_without_candidates",
                detail="Estos tópicos no dicen qué candidatos unen: quedan las palabras del LLM.",
                topics=without_candidates,
            )
        return merged
