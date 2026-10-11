"""
Estrategia "una pasada"
=======================
Descubre y asigna en el mismo pedido. Dos fases:

1. **Descubrir y asignar** (`fit`): todo el corpus, en lotes de
   `lote_descubrimiento` (0 = todo en un solo pedido). En cada lote el LLM
   recibe los tópicos encontrados hasta ese momento y devuelve los tópicos del
   lote (reusando los que ya existen o proponiendo nuevos) y a cuál pertenece
   cada mensaje:

       {"topics": [{"name": ..., "description": ..., "keywords": [...]}],
        "asignaciones": {"1": "Nombre del tópico", "2": "Otros"}}

   Una asignación puede nombrar el tópico o dar su número en la lista que se
   le mostró. Un nombre que no está en ninguna lista se toma como un tópico
   nuevo. No hay consolidación: los tópicos son los que fueron saliendo.
   `{k}` va en la consigna como máximo sugerido; si el LLM propone más,
   quedan todos y el log lo avisa.
2. **Asignación** (`transform` sobre datos nuevos): con la lista ya cerrada,
   igual que en TopicGPT (ver `comun.assign`).

Las asignaciones del entrenamiento salen del mismo pedido que los tópicos, así
que el `transform` que sigue al `fit` sobre los mismos textos las reusa en vez
de volver a preguntarle al LLM. `sample_size` no se usa: para asignar todo hay
que leer todo.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import numpy as np
from numpy.typing import NDArray

from lib import prompts_llm

from .base import Estrategia
from .comun import OTHER_TOPIC_NAME, assign, clean_topics, topics_from

if TYPE_CHECKING:
    from ..llm import LLMTopicModel


class UnaPasada(Estrategia):
    nombre = "una_pasada"

    def __init__(self) -> None:
        # Las asignaciones del último fit, para el transform que lo sigue sobre
        # los mismos textos. No va al .pkl: es de esta ejecución.
        self._ultimo_fit: tuple[tuple[str, ...], list[str | None]] | None = None

    def describir(self, modelo: LLMTopicModel) -> dict[str, Any]:
        return {"sample_size_ignorado": True}

    def fit(self, modelo: LLMTopicModel, textos: list[str], **kwargs: Any) -> None:
        instruction, examples = modelo._phase("descubrir_y_asignar")
        topics: dict[str, dict[str, Any]] = {}  # nombre en minúsculas -> tópico
        asignado: list[str | None] = [None] * len(textos)  # clave del tópico de cada texto

        pending = [i for i, t in enumerate(textos) if t and t.strip()]
        batches = modelo._batches(pending, modelo.lote_descubrimiento)
        failed = 0
        modelo._log.info("llm_una_pasada_start", total_docs=len(textos), batches=len(batches))

        for batch_number, batch in enumerate(batches, start=1):
            missing = batch
            # Un intento con el lote y otro sólo con los que faltaron.
            for _attempt in range(2):
                shown = list(topics.values())
                topics_text = "\n".join(
                    f"{i}. {t['name']}: {t['description']}" for i, t in enumerate(shown, start=1)
                ) or "(ninguno todavía)"
                data = modelo._ask_json(prompts_llm.renderizar(
                    instruction, topicos=topics_text, k=modelo.num_topics,
                    mensajes=modelo._format_messages([textos[i] for i in missing]),
                ), examples)

                for topic in clean_topics(topics_from(data) or []):
                    topics.setdefault(topic["name"].casefold(), topic)

                answered = self._read_assignments(data, len(missing), shown, topics)
                for position, key in answered.items():
                    asignado[missing[position]] = key
                missing = [doc for pos, doc in enumerate(missing) if pos not in answered]
                if not missing:
                    break
            failed += len(missing)

            modelo._log.info(
                "llm_una_pasada_progress",
                batch=batch_number,
                total_batches=len(batches),
                topics=len(topics),
                failed=failed,
                secs=modelo._log.segundos,
            )

        if not topics:
            raise RuntimeError(
                "El LLM no propuso ningún tópico. Revisar el log: 'llm_invalid_response'."
            )
        if failed:
            modelo._log.warning(
                "llm_assign_failed_docs",
                detail=f"Sin respuesta válida del LLM: van a '{OTHER_TOPIC_NAME}'.",
                failed=failed,
                total_docs=len(textos),
            )
        if len(topics) > modelo.num_topics:
            modelo._log.warning(
                "llm_k_superado",
                detail="El LLM propuso más tópicos que el máximo sugerido (num_topics): quedan todos.",
                topics=len(topics),
                num_topics=modelo.num_topics,
            )

        modelo.topics_ = list(topics.values())
        modelo.estado_ = {}
        self._ultimo_fit = (tuple(textos), asignado)

    def transform(self, modelo: LLMTopicModel, textos: list[str], **kwargs: Any) -> NDArray[np.floating]:
        if self._ultimo_fit is not None and self._ultimo_fit[0] == tuple(textos):
            keys = [t["name"].casefold() for t in modelo.topics_]
            other_column = len(keys)
            p_zd = np.zeros((len(textos), other_column + 1))
            for i, key in enumerate(self._ultimo_fit[1]):
                p_zd[i, keys.index(key) if key in keys else other_column] = 1.0
            modelo._log.info(
                "llm_transform_done",
                total_docs=len(textos),
                other=int(p_zd[:, other_column].sum()),
                reused_from_fit=True,
                secs=modelo._log.segundos,
            )
            return p_zd
        return assign(modelo, textos)

    @staticmethod
    def _read_assignments(
        data: Any, n_texts: int, shown: list[dict[str, Any]], topics: dict[str, dict[str, Any]],
    ) -> dict[int, str | None]:
        """{posición del mensaje -> clave del tópico, o None para "Otros"}.

        El valor puede ser el nombre del tópico o su número en la lista que se
        le mostró al LLM (0 = "Otros"). Un nombre desconocido se agrega como
        tópico nuevo, sin descripción.
        """
        if not isinstance(data, dict):
            return {}
        assignments = data.get("asignaciones")
        if not isinstance(assignments, dict):
            return {}

        result: dict[int, str | None] = {}
        for raw_number, value in assignments.items():
            try:
                position = int(raw_number) - 1
            except (TypeError, ValueError):
                continue
            if not 0 <= position < n_texts:
                continue
            if isinstance(value, bool):
                continue
            if isinstance(value, int) or (isinstance(value, str) and value.strip().isdigit()):
                number = int(value)
                if number == 0:
                    result[position] = None
                elif 1 <= number <= len(shown):
                    result[position] = shown[number - 1]["name"].casefold()
                continue
            name = str(value or "").strip()
            if not name:
                continue
            key = name.casefold()
            if key == OTHER_TOPIC_NAME.casefold():
                result[position] = None
                continue
            topics.setdefault(key, {"name": name, "description": "", "keywords": []})
            result[position] = key
        return result
