"""
LLM Topic Model (estilo TopicGPT)
=================================
Propósito:
----------
Modelo de tópicos que, en vez de estimar distribuciones de palabras (BTM,
LDA), le pide a un LLM que lea los mensajes, proponga tópicos y clasifique
cada mensaje en uno de ellos. Cumple `BaseTopicModel`, así que el orquestador
lo entrena, lo guarda y persiste sus resultados igual que a BTM.

Cómo funciona (adaptado de TopicGPT):
-------------------------------------
1. **Descubrimiento** (`fit`): se toma una muestra de `sample_size` mensajes y
   se le pasan al LLM en lotes de `batch_size`, junto con la lista de tópicos
   encontrados hasta ese momento. El LLM reusa un tópico existente o propone
   uno nuevo; se cuenta en cuántos lotes aparece cada uno.
2. **Consolidación** (`fit`): el LLM recibe todos los candidatos con su
   frecuencia y los reduce a como máximo `num_topics` tópicos finales (une los
   parecidos, descarta los muy específicos). Cada uno trae nombre,
   descripción y palabras clave.
3. **Asignación** (`transform`): cada mensaje se clasifica en uno de los
   tópicos finales o en "Otros", también en lotes de `batch_size` mensajes
   por pedido. Los mensajes que el LLM no devuelve se reintentan una vez; si
   siguen sin respuesta, van a "Otros" y se cuentan como fallidos en el log.

Sirve cualquier modelo de generación de texto de HuggingFace, instruct o base
(ver `prompt_format` y `llm_hf.py`). Con un modelo base hay que esperar más
respuestas inválidas que con uno instruct.

Diferencias con BTM que hay que tener en cuenta:
------------------------------------------------
- La asignación es dura: cada mensaje tiene un único tópico, con
  probabilidad 1.0 (la matriz de `transform` es one-hot).
- Siempre hay un tópico más que los consolidados: "Otros", en la última
  columna.
- Puede haber menos de `num_topics` tópicos si el LLM no encuentra tantos.
- Las palabras clave de `get_topics` las escribe el LLM y no tienen pesos
  (todas valen 1.0). No salen de contar palabras del corpus, así que alguna
  puede no aparecer textualmente en los mensajes.
- No es determinista del todo: aun con `temperature=0` la salida puede
  variar entre máquinas o versiones de librerías. Lo entrenado (la lista de
  tópicos) sí queda fijo en el `.pkl`, y la inferencia posterior usa esa
  misma lista.

Referencias:
------------
- Pham, C. M., Hoyle, A., Sun, S., Resnik, P., & Iyyer, M. (2024).
  TopicGPT: A Prompt-based Topic Modeling Framework. In NAACL 2024.
"""

from __future__ import annotations

import json
import pickle
import random
from pathlib import Path
from typing import TYPE_CHECKING, Any, Sequence

import numpy as np
from numpy.typing import NDArray

from .base import BaseTopicModel
from .btm import _null_log
from .llm_hf import PROMPT_FORMATS, HFGenerator

if TYPE_CHECKING:
    from lib.joblog import JobLog


OTHER_TOPIC_NAME = "Otros"

# Tope de candidatos que se muestran en el prompt de descubrimiento (los más
# frecuentes). Sin tope, la lista crece con cada lote y el prompt también.
_MAX_CANDIDATES_IN_PROMPT = 100

# Largo mínimo de una línea de la consigna para que, si aparece tal cual en la
# respuesta, se la tome como eco del prompt. Más corto daría falsos positivos
# con nombres de tópicos o mensajes breves.
_MIN_ECHO_CHARS = 40

# Los prompts van en español porque el corpus es en español. Las llaves
# dobles ({{ }}) son llaves literales para `str.format`.
_DISCOVERY_PROMPT = """Estás analizando mensajes de redes sociales con participación uruguaya para descubrir de qué temas hablan.

Tópicos encontrados hasta ahora:
{topics}

Mensajes:
{messages}

Identificá los tópicos presentes en estos mensajes. Si un mensaje corresponde a un tópico de la lista, repetí su nombre exacto; si no, proponé uno nuevo. Los tópicos tienen que ser generales y reutilizables (por ejemplo "Fútbol uruguayo", no "El gol de Suárez del domingo"). Ignorá los mensajes sin contenido temático (saludos, risas, emojis sueltos).

Respondé únicamente con JSON, sin texto adicional, con este formato:
{{"topics": [{{"name": "Nombre del tópico", "description": "Qué abarca, en una oración."}}]}}"""

_CONSOLIDATION_PROMPT = """Estos son tópicos candidatos encontrados en un corpus de mensajes de redes sociales con participación uruguaya. Entre paréntesis, en cuántos lotes de mensajes apareció cada uno:

{topics}

Consolidalos en como máximo {k} tópicos finales: uní los que traten del mismo tema o de temas muy cercanos y descartá los muy específicos que aparecieron pocas veces. Cada tópico final tiene que ser distinto de los demás.

Para cada tópico final dá un nombre corto, una descripción de una oración y entre 5 y 10 palabras clave: palabras sueltas, en minúsculas, de las que usaría un mensaje sobre ese tema.

Respondé únicamente con JSON, sin texto adicional, con este formato:
{{"topics": [{{"name": "...", "description": "...", "keywords": ["...", "..."]}}]}}"""

_ASSIGNMENT_PROMPT = """Clasificá cada mensaje de redes sociales en el tópico que mejor le corresponda.

Tópicos:
{topics}
0. {other}: el mensaje no trata de ninguno de los tópicos anteriores o no tiene contenido temático.

Mensajes:
{messages}

Respondé únicamente con JSON, sin texto adicional: un objeto con el número de cada mensaje como clave y el número de su tópico como valor, por ejemplo {{"1": 3, "2": 0}}. Incluí todos los mensajes."""

# Un caso resuelto por fase: (entrada, respuesta). Sólo se usan con modelos
# base (prompt_format "completion"), que siguen mucho mejor un ejemplo que una
# consigna. Son cortos a propósito: cada uno se repite en todos los pedidos.
_DISCOVERY_EXAMPLE = (
    """Tópicos encontrados hasta ahora:
- Fútbol uruguayo: Partidos, clubes y jugadores del fútbol local.

Mensajes:
[1] Qué partidazo el de Peñarol anoche
[2] Subió de nuevo el boleto, no se puede más
[3] jajajaja""",
    '{"topics": [{"name": "Fútbol uruguayo", "description": "Partidos, clubes y jugadores del fútbol local."}, '
    '{"name": "Transporte público", "description": "Boleto, ómnibus y servicio de transporte."}]}',
)
_CONSOLIDATION_EXAMPLE = (
    """- Fútbol (5): Partidos de fútbol.
- Peñarol (2): Noticias del club Peñarol.
- Boleto (1): Precio del boleto de ómnibus.

Máximo de tópicos finales: 2""",
    '{"topics": [{"name": "Fútbol uruguayo", "description": "Partidos, clubes y jugadores del fútbol local.", '
    '"keywords": ["partido", "gol", "peñarol", "nacional", "cuadro"]}, '
    '{"name": "Transporte público", "description": "Boleto, ómnibus y servicio de transporte.", '
    '"keywords": ["boleto", "ómnibus", "parada", "tarifa", "línea"]}]}',
)
_ASSIGNMENT_EXAMPLE = (
    """Tópicos:
1. Fútbol uruguayo: Partidos, clubes y jugadores del fútbol local.
2. Transporte público: Boleto, ómnibus y servicio de transporte.
0. Otros: el mensaje no trata de ninguno de los tópicos anteriores o no tiene contenido temático.

Mensajes:
[1] Qué partidazo el de Peñarol anoche
[2] buen día a todos
[3] Subió de nuevo el boleto""",
    '{"1": 1, "2": 0, "3": 2}',
)


def _merge_objects(objects: list[dict]) -> dict:
    """Une varios objetos JSON en uno. Si una clave se repite con listas en
    los dos (ej. dos ``{"topics": [...]}`` seguidos), las listas se concatenan.
    """
    merged: dict = {}
    for obj in objects:
        for key, value in obj.items():
            if isinstance(merged.get(key), list) and isinstance(value, list):
                merged[key] = merged[key] + value
            else:
                merged[key] = value
    return merged


def _topics_from(data: Any) -> list | None:
    """La lista de tópicos de una respuesta de descubrimiento o consolidación:
    ``{"topics": [...]}`` o, si el modelo omitió el envoltorio, la lista sola.
    """
    if isinstance(data, dict):
        topics = data.get("topics")
        return topics if isinstance(topics, list) else None
    return data if isinstance(data, list) else None


class LLMTopicModel(BaseTopicModel):
    """Modelo de tópicos basado en un LLM (descubrimiento + asignación)."""

    def __init__(
        self,
        model: str,
        num_topics: int = 20,
        sample_size: int = 500,
        batch_size: int = 20,
        max_chars_per_message: int = 500,
        max_new_tokens: int = 2048,
        temperature: float = 0.0,
        seed: int | None = 42,
        prompt_format: str = "auto",
        log: JobLog | None = None,
    ) -> None:
        """Inicializa la configuración del modelo. No carga el LLM todavía.

        Args:
            model: Id del modelo en HuggingFace Hub (ej.
                ``"Qwen/Qwen2.5-1.5B-Instruct"``).
            num_topics: Máximo de tópicos finales (K), sin contar "Otros".
            sample_size: Mensajes que se leen en la fase de descubrimiento.
            batch_size: Mensajes por pedido al LLM, en descubrimiento y en
                asignación. Más grande = menos pedidos, pero prompts más
                largos y más riesgo de que el LLM se saltee alguno.
            max_chars_per_message: Cada mensaje se recorta a este largo dentro
                del prompt, para acotar su tamaño.
            max_new_tokens: Límite de la respuesta del LLM. La consolidación
                es la respuesta más larga (K tópicos con descripción y
                palabras clave).
            temperature: 0.0 = lo más determinista posible.
            seed: Semilla para elegir la muestra de descubrimiento.
            prompt_format: ``"auto"`` (default), ``"chat"`` (modelos
                instruct) o ``"completion"`` (modelos base). En ``"auto"`` se
                usa ``"chat"`` si el modelo tiene plantilla de chat. Ver
                `llm_hf.py`.
            log: :class:`~lib.joblog.JobLog` del orquestador (opcional).

        Raises:
            ValueError: Si algún parámetro es inválido.
        """
        if not model:
            raise ValueError("model es obligatorio (id del modelo en HuggingFace Hub).")
        for name, value in (
            ("num_topics", num_topics),
            ("sample_size", sample_size),
            ("batch_size", batch_size),
            ("max_chars_per_message", max_chars_per_message),
            ("max_new_tokens", max_new_tokens),
        ):
            if value < 1:
                raise ValueError(f"{name} debe ser >= 1, recibió {value}.")
        if prompt_format not in PROMPT_FORMATS:
            raise ValueError(f"prompt_format debe ser uno de {PROMPT_FORMATS}, recibió {prompt_format!r}.")

        self.model = model
        self.num_topics = num_topics
        self.sample_size = sample_size
        self.batch_size = batch_size
        self.max_chars_per_message = max_chars_per_message
        self.max_new_tokens = max_new_tokens
        self.temperature = temperature
        self.seed = seed
        self.prompt_format = prompt_format
        self._log: JobLog | Any = log or _null_log

        self._generate: HFGenerator | None = None
        # Estado aprendido en fit(): se guarda en el .pkl.
        self.topics_: list[dict[str, Any]] | None = None
        self.candidates_: list[dict[str, Any]] | None = None

        self._log.info(
            "llm_init",
            model=model,
            K=num_topics,
            sample_size=sample_size,
            batch_size=batch_size,
            prompt_format=prompt_format,
        )

    # ------------------------------------------------------------------
    # Acceso al LLM
    # ------------------------------------------------------------------

    def _config(self) -> dict[str, Any]:
        """Hiperparámetros del constructor, para serializar y restaurar."""
        return {
            "model": self.model,
            "num_topics": self.num_topics,
            "sample_size": self.sample_size,
            "batch_size": self.batch_size,
            "max_chars_per_message": self.max_chars_per_message,
            "max_new_tokens": self.max_new_tokens,
            "temperature": self.temperature,
            "seed": self.seed,
            "prompt_format": self.prompt_format,
        }

    def _ask_json(self, prompt: str, example: tuple[str, str]) -> Any | None:
        """Le pasa el prompt al LLM y devuelve la respuesta ya parseada como
        JSON, o None si no se pudo parsear (se registra un warning).

        Args:
            prompt: La consigna, con los datos.
            example: ``(entrada, respuesta)`` de un caso resuelto de la misma
                fase; sólo se usa con modelos base.

        Los errores de carga del modelo no se atrapan: cortan el run, porque
        no se arreglan solos en el lote siguiente.
        """
        if self._generate is None:
            self._generate = HFGenerator(
                self.model, self.max_new_tokens, self.temperature, self.prompt_format, self._log,
            )
        # Fuera del try: un error de configuración (ej. "chat" en un modelo sin
        # plantilla) también es ValueError y no tiene que pasar por respuesta
        # inválida.
        self._generate.load()
        try:
            raw = self._generate(prompt, example)
            self._reject_echo(raw, prompt)
            data = self._parse_json(raw)
            if self._generate.prompt_format == "completion" and data == json.loads(example[1]):
                raise ValueError("la respuesta es la del ejemplo resuelto, copiada")
            return data
        except ValueError as error:
            # Incluye json.JSONDecodeError.
            self._log.warning("llm_invalid_response", error=str(error)[:300])
            return None

    @staticmethod
    def _reject_echo(raw: str, prompt: str) -> None:
        """Falla si la respuesta repite una línea larga de la consigna. Los
        modelos chicos a veces devuelven el prompt en vez de responder, y el
        parser terminaría tomando como respuesta el JSON de ejemplo que trae
        la consigna.
        """
        for line in prompt.splitlines():
            line = line.strip()
            if len(line) >= _MIN_ECHO_CHARS and line in raw:
                raise ValueError(f"la respuesta repite la consigna: {line[:80]!r}")

    @staticmethod
    def _parse_json(raw: str) -> Any:
        """Extrae el JSON de la respuesta.

        Los modelos chicos suelen envolverlo en ```json ... ```, agregar texto
        antes o después, partirlo en varios objetos seguidos o devolver una
        lista de objetos sueltos (``[{"1": 3}, {"2": 0}]``). Se leen todos los
        valores JSON del texto; si son varios objetos, o una lista de objetos
        de una sola clave, se unen en uno. Una lista de tópicos se devuelve
        como lista: cada fase decide qué hacer con ella.
        """
        decoder = json.JSONDecoder()
        values: list[Any] = []
        pos = 0
        while True:
            starts = [i for i in (raw.find("{", pos), raw.find("[", pos)) if i != -1]
            if not starts:
                break
            start = min(starts)
            try:
                value, pos = decoder.raw_decode(raw, start)
            except json.JSONDecodeError:
                pos = start + 1
                continue
            values.append(value)

        if not values:
            raise ValueError(f"la respuesta no trae JSON válido: {raw[:200]!r}")
        if len(values) == 1:
            value = values[0]
            if isinstance(value, list) and value and all(
                isinstance(v, dict) and len(v) == 1 for v in value
            ):
                return _merge_objects(value)
            return value
        if all(isinstance(v, dict) for v in values):
            return _merge_objects(values)
        return values[0]

    def _format_messages(self, texts: Sequence[str]) -> str:
        """Mensajes numerados desde 1, en una línea cada uno y recortados."""
        return "\n".join(
            f"[{i}] {' '.join(text.split())[:self.max_chars_per_message]}"
            for i, text in enumerate(texts, start=1)
        )

    def _batches(self, items: list) -> list[list]:
        return [items[i:i + self.batch_size] for i in range(0, len(items), self.batch_size)]

    # ------------------------------------------------------------------
    # Fases de TopicGPT
    # ------------------------------------------------------------------

    def _discover(self, sample: list[str]) -> list[dict[str, Any]]:
        """Fase 1: tópicos candidatos, ordenados de más a menos frecuentes."""
        candidates: dict[str, dict[str, Any]] = {}
        failed_batches = 0
        batches = self._batches(sample)

        for batch_number, batch in enumerate(batches, start=1):
            ranked = sorted(candidates.values(), key=lambda c: -c["count"])
            topics_text = "\n".join(
                f"- {c['name']}: {c['description']}"
                for c in ranked[:_MAX_CANDIDATES_IN_PROMPT]
            ) or "(ninguno todavía)"

            data = self._ask_json(_DISCOVERY_PROMPT.format(
                topics=topics_text, messages=self._format_messages(batch),
            ), _DISCOVERY_EXAMPLE)
            topics = _topics_from(data)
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

            self._log.info(
                "llm_discovery_progress",
                batch=batch_number,
                total_batches=len(batches),
                candidates=len(candidates),
                secs=self._log.segundos,
            )

        if failed_batches:
            self._log.warning(
                "llm_discovery_failed_batches",
                failed=failed_batches,
                total_batches=len(batches),
            )
        return sorted(candidates.values(), key=lambda c: -c["count"])

    def _consolidate(self, candidates: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Fase 2: reduce los candidatos a como máximo `num_topics` tópicos."""
        prompt = _CONSOLIDATION_PROMPT.format(
            topics="\n".join(
                f"- {c['name']} ({c['count']}): {c['description']}" for c in candidates
            ),
            k=self.num_topics,
        )

        # Un reintento: es un único pedido y sin él no hay modelo.
        for _attempt in range(2):
            data = self._ask_json(prompt, _CONSOLIDATION_EXAMPLE)
            topics = _topics_from(data)
            if not isinstance(topics, list):
                continue

            final: list[dict[str, Any]] = []
            seen: set[str] = set()
            for topic in topics:
                if not isinstance(topic, dict):
                    continue
                name = str(topic.get("name") or "").strip()
                key = name.casefold()
                # "Otros" lo agrega el modelo siempre al final; si el LLM
                # propone uno propio quedarían dos.
                if not name or key in seen or key == OTHER_TOPIC_NAME.casefold():
                    continue
                seen.add(key)
                keywords = topic.get("keywords")
                if not isinstance(keywords, list):
                    keywords = []
                final.append({
                    "name": name,
                    "description": str(topic.get("description") or "").strip(),
                    # Sin repetidos y respetando el orden en que las dio el LLM.
                    "keywords": list(dict.fromkeys(
                        str(k).strip().lower() for k in keywords if str(k).strip()
                    )),
                })
            if final:
                return final[:self.num_topics]

        raise RuntimeError(
            "El LLM no devolvió una lista de tópicos válida en la consolidación "
            "(dos intentos). Revisar el log: 'llm_invalid_response'."
        )

    def _assign(self, texts: list[str]) -> dict[int, int]:
        """Fase 3, un pedido: {posición en `texts` -> columna de la matriz}.
        Los mensajes que el LLM no devolvió (o con un tópico fuera de rango)
        no aparecen en el resultado.
        """
        k = len(self.topics_)
        topics_text = "\n".join(
            f"{i}. {t['name']}: {t['description']}" for i, t in enumerate(self.topics_, start=1)
        )
        data = self._ask_json(_ASSIGNMENT_PROMPT.format(
            topics=topics_text, other=OTHER_TOPIC_NAME, messages=self._format_messages(texts),
        ), _ASSIGNMENT_EXAMPLE)
        if not isinstance(data, dict):
            return {}
        # Algunos modelos lo envuelven: {"asignaciones": {"1": 3, ...}}.
        if len(data) == 1:
            (only_value,) = data.values()
            if isinstance(only_value, dict):
                data = only_value

        assigned: dict[int, int] = {}
        for key, value in data.items():
            try:
                message_number, topic_number = int(key), int(value)
            except (TypeError, ValueError):
                continue
            if 1 <= message_number <= len(texts) and 0 <= topic_number <= k:
                # El tópico 0 del prompt es "Otros", que va en la última columna.
                assigned[message_number - 1] = topic_number - 1 if topic_number > 0 else k
        return assigned

    # ------------------------------------------------------------------
    # Interfaz BaseTopicModel
    # ------------------------------------------------------------------

    @staticmethod
    def _validate_ids(ids: Sequence[int] | None, texts_list: list[str]) -> None:
        if ids is not None and len(ids) != len(texts_list):
            raise ValueError(
                f"La longitud de 'ids' ({len(ids)}) debe coincidir "
                f"con la de 'texts' ({len(texts_list)})."
            )

    def _ensure_fitted(self) -> None:
        if self.topics_ is None:
            raise RuntimeError("El modelo no ha sido entrenado. Llame a fit() primero.")

    def fit(
        self,
        texts: Sequence[str],
        ids: Sequence[int] | None = None,
        **kwargs: Any,
    ) -> LLMTopicModel:
        """Descubre y consolida los tópicos sobre una muestra de los textos.

        Returns:
            self: La instancia con `topics_` cargado.

        Raises:
            ValueError: Si no hay textos con contenido o `ids` no coincide.
            RuntimeError: Si el LLM no propone ningún tópico.
        """
        if kwargs:
            self._log.warning("llm_fit_kwargs_ignored", keys=list(kwargs.keys()))

        texts_list = list(texts)
        self._validate_ids(ids, texts_list)
        non_empty = [t for t in texts_list if t and t.strip()]
        if not non_empty:
            raise ValueError("El corpus no tiene textos con contenido. fit() necesita al menos uno.")

        sample = random.Random(self.seed).sample(non_empty, min(self.sample_size, len(non_empty)))
        self._log.info("llm_discovery_start", sample=len(sample), total_docs=len(texts_list))

        self.candidates_ = self._discover(sample)
        if not self.candidates_:
            raise RuntimeError(
                "El LLM no propuso ningún tópico en la fase de descubrimiento. "
                "Revisar el log: 'llm_invalid_response'."
            )
        self._log.info("llm_candidates_ready", candidates=len(self.candidates_))

        self.topics_ = self._consolidate(self.candidates_)
        self._log.info(
            "llm_fit_done",
            topics=len(self.topics_),
            names=[t["name"] for t in self.topics_],
            secs=self._log.segundos,
        )
        return self

    def transform(
        self,
        texts: Sequence[str],
        ids: Sequence[int] | None = None,
        **kwargs: Any,
    ) -> NDArray[np.floating]:
        """Clasifica cada texto en un tópico (o en "Otros").

        Returns:
            Matriz one-hot de forma ``(n_docs, len(topics_) + 1)``; la última
            columna es "Otros".

        Raises:
            RuntimeError: Si el modelo no ha sido entrenado.
            ValueError: Si texts está vacío o ids no coincide en longitud.
        """
        if kwargs:
            self._log.warning("llm_transform_kwargs_ignored", keys=list(kwargs.keys()))
        self._ensure_fitted()

        texts_list = list(texts)
        if not texts_list:
            raise ValueError("La secuencia de textos está vacía.")
        self._validate_ids(ids, texts_list)

        other_column = len(self.topics_)
        p_zd = np.zeros((len(texts_list), other_column + 1))

        # Los vacíos van directo a "Otros", sin gastar un pedido.
        pending = []
        for i, text in enumerate(texts_list):
            if text and text.strip():
                pending.append(i)
            else:
                p_zd[i, other_column] = 1.0

        failed = 0
        batches = self._batches(pending)
        for batch_number, batch in enumerate(batches, start=1):
            missing = batch
            # Un intento con el lote y otro sólo con los que faltaron.
            for _attempt in range(2):
                assigned = self._assign([texts_list[i] for i in missing])
                for position, column in assigned.items():
                    p_zd[missing[position], column] = 1.0
                missing = [doc for pos, doc in enumerate(missing) if pos not in assigned]
                if not missing:
                    break
            for doc in missing:
                p_zd[doc, other_column] = 1.0
            failed += len(missing)

            self._log.info(
                "llm_assign_progress",
                batch=batch_number,
                total_batches=len(batches),
                failed=failed,
                secs=self._log.segundos,
            )

        if failed:
            self._log.warning(
                "llm_assign_failed_docs",
                detail=f"Sin respuesta válida del LLM: van a '{OTHER_TOPIC_NAME}'.",
                failed=failed,
                total_docs=len(texts_list),
            )
        self._log.info(
            "llm_transform_done",
            total_docs=len(texts_list),
            other=int(p_zd[:, other_column].sum()),
            failed=failed,
            secs=self._log.segundos,
        )
        return p_zd

    def get_topics(self, top_n: int = 10) -> list[dict[str, Any]]:
        """Tópicos finales más "Otros", en el mismo orden que las columnas de
        `transform`.

        Returns:
            Lista de diccionarios con ``topic_id``, ``words`` (palabras clave
            del LLM con peso 1.0: no tienen pesos reales), ``name`` y
            ``description``.
        """
        self._ensure_fitted()
        topics = [
            {
                "topic_id": i,
                "words": [(word, 1.0) for word in topic["keywords"][:top_n]],
                "name": topic["name"],
                "description": topic["description"],
            }
            for i, topic in enumerate(self.topics_)
        ]
        topics.append({
            "topic_id": len(self.topics_),
            "words": [(OTHER_TOPIC_NAME.lower(), 1.0)],
            "name": OTHER_TOPIC_NAME,
            "description": "Mensajes que no corresponden a ninguno de los tópicos anteriores.",
        })
        return topics

    # ------------------------------------------------------------------
    # Serialización
    # ------------------------------------------------------------------

    def save(self, path: str | Path) -> None:
        """Guarda la configuración y los tópicos aprendidos. No guarda el LLM:
        se vuelve a cargar en el primer pedido después de `load`.

        Raises:
            RuntimeError: Si el modelo no ha sido entrenado.
        """
        self._ensure_fitted()
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        state = {
            "config": self._config(),
            "topics_": self.topics_,
            "candidates_": self.candidates_,
        }
        with open(path, "wb") as f:
            pickle.dump(state, f, protocol=pickle.HIGHEST_PROTOCOL)
        self._log.info("llm_model_saved", path=str(path))

    @classmethod
    def load(cls, path: str | Path, log: JobLog | None = None) -> LLMTopicModel:
        """Restaura un modelo guardado con `save`, listo para `transform`.

        Raises:
            FileNotFoundError: Si el archivo no existe.
        """
        with open(Path(path), "rb") as f:
            state = pickle.load(f)  # noqa: S301
        instance = cls(**state["config"], log=log)
        instance.topics_ = state["topics_"]
        instance.candidates_ = state["candidates_"]
        instance._log.info("llm_model_loaded", path=str(path))
        return instance
