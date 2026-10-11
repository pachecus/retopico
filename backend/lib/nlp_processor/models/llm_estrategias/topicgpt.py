"""
Estrategia TopicGPT
===================
Adaptada de TopicGPT (Pham et al., NAACL 2024). Tres fases:

1. **Descubrimiento** (`fit`): una muestra de `sample_size` mensajes, en lotes
   de `lote_descubrimiento`, junto con la lista de tópicos encontrados hasta
   ese momento. El LLM reusa un tópico existente o propone uno nuevo; se cuenta
   en cuántos lotes aparece cada uno.
2. **Consolidación** (`fit`): un único pedido con todos los candidatos y su
   frecuencia, que los reduce a como máximo `num_topics` tópicos finales, cada
   uno con nombre, descripción y palabras clave.
3. **Asignación** (`transform`): cada mensaje a un tópico final o a "Otros",
   en lotes de `lote_asignacion` (ver `comun.assign`).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import numpy as np
from numpy.typing import NDArray

from lib import prompts_llm

from .base import Estrategia
from .comun import assign, clean_topics, topics_from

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
        modelo.topics_ = self._consolidate(modelo, candidates)
        modelo.estado_ = {"candidatos": candidates}

    def transform(self, modelo: LLMTopicModel, textos: list[str], **kwargs: Any) -> NDArray[np.floating]:
        return assign(modelo, textos)

    @staticmethod
    def _discover(modelo: LLMTopicModel, sample: list[str]) -> list[dict[str, Any]]:
        """Fase 1: tópicos candidatos, ordenados de más a menos frecuentes."""
        instruction, examples = modelo._phase("descubrimiento")
        candidates: dict[str, dict[str, Any]] = {}
        failed_batches = 0
        batches = modelo._batches(sample, modelo.lote_descubrimiento)

        for batch_number, batch in enumerate(batches, start=1):
            ranked = sorted(candidates.values(), key=lambda c: -c["count"])
            topics_text = "\n".join(
                f"- {c['name']}: {c['description']}"
                for c in ranked[:MAX_CANDIDATES_IN_PROMPT]
            ) or "(ninguno todavía)"

            data = modelo._ask_json(prompts_llm.renderizar(
                instruction, topicos=topics_text, mensajes=modelo._format_messages(batch),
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
                key = name.casefold()
                if key in candidates:
                    candidates[key]["count"] += 1
                else:
                    candidates[key] = {
                        "name": name,
                        "description": str(topic.get("description") or "").strip(),
                        "count": 1,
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
        return sorted(candidates.values(), key=lambda c: -c["count"])

    @staticmethod
    def _consolidate(modelo: LLMTopicModel, candidates: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Fase 2: reduce los candidatos a como máximo `num_topics` tópicos."""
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
                return final

        raise RuntimeError(
            "El LLM no devolvió una lista de tópicos válida en la consolidación "
            "(dos intentos). Revisar el log: 'llm_invalid_response'."
        )
