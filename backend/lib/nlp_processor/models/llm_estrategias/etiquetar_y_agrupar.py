"""
Estrategia "etiquetar y agrupar": el LLM le pone un título corto a cada mensaje,
sin lista previa, y después agrupa los títulos distintos (los `MAX_ETIQUETAS`
más frecuentes) en como máximo `num_topics` tópicos. Al entrenar sólo pasan por
`comun.assign` los mensajes cuyo título no quedó en ningún tópico; al inferir,
todos.
"""

from __future__ import annotations

from collections import Counter
from typing import TYPE_CHECKING, Any

import numpy as np
from numpy.typing import NDArray

from lib import prompts_llm

from .base import Estrategia
from .comun import (
    assign, clean_topics, keys_from_matrix, matrix_from_keys, resolve_reference, reuse_fit,
    topics_from,
)

if TYPE_CHECKING:
    from ..llm import LLMTopicModel

# Títulos distintos que se muestran en la agrupación (los más frecuentes). Con
# miles de mensajes salen miles de títulos y no entrarían en el contexto: los
# mensajes de los que quedan afuera se asignan en el paso 3.
MAX_ETIQUETAS = 300

# Para estimar el largo de la respuesta de la agrupación, que repite cada título
# dentro de `etiquetas`: tokens por título y por tópico (nombre, descripción y
# palabras clave). Es una cuenta gruesa, para avisar antes de etiquetar.
TOKENS_POR_ETIQUETA = 10
TOKENS_POR_TOPICO = 60


class EtiquetarYAgrupar(Estrategia):
    nombre = "etiquetar_y_agrupar"

    def __init__(self) -> None:
        self._ultimo_fit: tuple[tuple[str, ...], list[str | None]] | None = None

    def describir(self, modelo: LLMTopicModel) -> dict[str, Any]:
        return {"sample_size_ignorado": True}

    def fit(self, modelo: LLMTopicModel, textos: list[str], **kwargs: Any) -> None:
        # La agrupación llega después de etiquetar todo el corpus: si su respuesta no
        # entra en `max_new_tokens` se corta y el run falla al final. Se avisa antes.
        con_contenido = sum(1 for t in textos if t and t.strip())
        estimados = (min(MAX_ETIQUETAS, con_contenido) * TOKENS_POR_ETIQUETA
                     + modelo.num_topics * TOKENS_POR_TOPICO)
        if modelo.max_new_tokens is not None and estimados > modelo.max_new_tokens:
            modelo._log.warning(
                "llm_agrupacion_puede_no_entrar",
                detail="La respuesta de la agrupación repite los títulos y puede no entrar en "
                       "max_new_tokens: si se corta, el run falla después de etiquetar todo.",
                tokens_estimados=estimados,
                max_new_tokens=modelo.max_new_tokens,
            )
        labels = self._label(modelo, textos)  # posición -> título (en minúsculas)
        if not labels:
            raise RuntimeError(
                "El LLM no le puso título a ningún mensaje. Revisar el log: 'llm_invalid_response'."
            )
        counts = Counter(labels.values())
        modelo._log.info("llm_labels_ready", labeled=len(labels), distinct=len(counts))

        topics, label_to_topic = self._group(modelo, counts)
        modelo.topics_ = topics

        keys: list[str | None] = [None] * len(textos)
        pending = []
        for i, text in enumerate(textos):
            if not (text and text.strip()):
                continue
            key = label_to_topic.get(labels.get(i))
            if key is None:
                pending.append(i)
            else:
                keys[i] = key
        if pending:
            modelo._log.info("llm_assign_ungrouped", docs=len(pending))
            assigned = keys_from_matrix(modelo, assign(modelo, [textos[i] for i in pending]))
            for i, key in zip(pending, assigned):
                keys[i] = key

        modelo.estado_ = {"etiquetas": dict(sorted(label_to_topic.items()))}
        self._ultimo_fit = (tuple(textos), keys)

    def transform(self, modelo: LLMTopicModel, textos: list[str], **kwargs: Any) -> NDArray[np.floating]:
        reused = reuse_fit(modelo, self._ultimo_fit, textos)
        return reused if reused is not None else assign(modelo, textos)

    @staticmethod
    def _label(modelo: LLMTopicModel, textos: list[str]) -> dict[int, str]:
        """Fase 1: un título por mensaje con contenido, {posición -> título}."""
        instruction, examples = modelo._phase("etiquetado")
        pending = [i for i, t in enumerate(textos) if t and t.strip()]
        batches = modelo._batches(pending, modelo.lote_descubrimiento)
        labels: dict[int, str] = {}
        failed = 0
        for batch_number, batch in enumerate(batches, start=1):
            missing = batch
            for _attempt in range(2):
                data = modelo._ask_json(prompts_llm.renderizar(
                    instruction, mensajes=modelo._format_messages([textos[i] for i in missing]),
                ), examples)
                if isinstance(data, dict) and len(data) == 1 and isinstance(next(iter(data.values())), dict):
                    data = next(iter(data.values()))  # {"etiquetas": {...}}
                answered = set()
                for raw_number, value in (data or {}).items() if isinstance(data, dict) else ():
                    try:
                        position = int(raw_number) - 1
                    except (TypeError, ValueError):
                        continue
                    label = " ".join(str(value or "").split()).strip().lower()
                    if 0 <= position < len(missing) and label:
                        labels[missing[position]] = label
                        answered.add(position)
                missing = [doc for pos, doc in enumerate(missing) if pos not in answered]
                if not missing:
                    break
            failed += len(missing)
            modelo._log.info(
                "llm_label_progress", batch=batch_number, total_batches=len(batches),
                failed=failed, secs=modelo._log.segundos,
            )
        if failed:
            modelo._log.warning(
                "llm_label_failed_docs",
                detail="Sin título del LLM: se asignan en el paso de asignación.",
                failed=failed,
            )
        return labels

    @staticmethod
    def _group(modelo: LLMTopicModel, counts: Counter) -> tuple[list[dict[str, Any]], dict[str, str]]:
        """Fase 2: tópicos finales y {título -> clave del tópico}."""
        instruction, examples = modelo._phase("agrupacion")
        shown = counts.most_common(MAX_ETIQUETAS)
        if len(counts) > MAX_ETIQUETAS:
            modelo._log.warning(
                "llm_labels_truncated",
                detail="Hay más títulos distintos de los que entran en la agrupación: los "
                       "mensajes de los que quedan afuera se asignan después.",
                distinct=len(counts),
                shown=MAX_ETIQUETAS,
            )
        prompt = prompts_llm.renderizar(
            instruction,
            etiquetas="\n".join(f"- {label} ({n})" for label, n in shown),
            k=modelo.num_topics,
        )
        for _attempt in range(2):
            raw_topics = topics_from(modelo._ask_json(prompt, examples))
            if not isinstance(raw_topics, list):
                continue
            topics = clean_topics(raw_topics, limit=modelo.num_topics)
            if not topics:
                continue
            kept = {t["name"].casefold() for t in topics}
            # El LLM a veces copia el título como se le mostró, con la cuenta ("(12)").
            known = {label.casefold(): label for label, _ in shown}
            label_to_topic: dict[str, str] = {}
            for raw in raw_topics:
                if not isinstance(raw, dict):
                    continue
                key = str(raw.get("name") or "").strip().casefold()
                if key not in kept or not isinstance(raw.get("etiquetas"), list):
                    continue
                for label in raw["etiquetas"]:
                    found = resolve_reference(label, set(known))
                    label = known[found] if found else " ".join(str(label or "").split()).strip().lower()
                    if label:
                        label_to_topic.setdefault(label, key)
            return topics, label_to_topic
        raise RuntimeError(
            "El LLM no devolvió una agrupación válida (dos intentos). Revisar el log: "
            "'llm_invalid_response'. Si la respuesta se cortó, subir max_new_tokens: "
            "repite cada título dentro de 'etiquetas' (ver 'llm_agrupacion_puede_no_entrar')."
        )
