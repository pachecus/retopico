"""
LLM Topic Model
===============
Propósito:
----------
Modelo de tópicos que, en vez de estimar distribuciones de palabras (BTM,
LDA), le pide a un LLM que lea los mensajes, proponga tópicos y clasifique
cada mensaje en uno de ellos. Cumple `BaseTopicModel`, así que el orquestador
lo entrena, lo guarda y persiste sus resultados igual que a BTM.

Tres cosas se eligen por separado, porque son lo que se experimenta:

- **Qué se le dice**: el prompt (`lib/prompts_llm`), con la consigna y de 0 a
  N ejemplos de cada fase. Se elige con el parámetro `prompt`.
- **Con qué forma**: la estrategia del prompt (`llm_estrategias/`), que decide
  qué pedidos se hacen y en qué orden. Por ejemplo `topicgpt`: descubrir por
  lotes, consolidar y asignar por lotes.
- **De a cuánto**: `lote_descubrimiento` y `lote_asignacion` (mensajes por
  pedido; 0 = todos en uno) y `sample_size` (mensajes que se leen para
  descubrir; 0 = todos).

Esta clase es la cáscara: valida los parámetros, guarda y carga, y le presta a
la estrategia las herramientas comunes (pedir JSON al LLM con las defensas,
numerar mensajes, armar lotes). `fit` y `transform` los hace la estrategia.

Sirve cualquier modelo de generación de texto de HuggingFace, instruct o base
(ver `prompt_format` y `llm_hf.py`). Con un modelo base hay que esperar más
respuestas inválidas que con uno instruct.

Diferencias con BTM que hay que tener en cuenta:
------------------------------------------------
- La asignación es dura: cada mensaje tiene un único tópico, con
  probabilidad 1.0 (la matriz de `transform` es one-hot).
- Siempre hay un tópico más que los de la estrategia: "Otros", en la última
  columna.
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

from lib import prompts_llm

from .base import BaseTopicModel
from .btm import _null_log
from .llm_estrategias import obtener as obtener_estrategia
from .llm_estrategias.comun import OTHER_TOPIC_NAME, merge_objects
from .llm_hf import PROMPT_FORMATS, HFGenerator

if TYPE_CHECKING:
    from lib.joblog import JobLog

    from ..ejecucion import ConfigCarga


# Largo mínimo de una línea de la consigna para que, si aparece tal cual en la
# respuesta, se la tome como eco del prompt. Más corto daría falsos positivos
# con nombres de tópicos o mensajes breves.
_MIN_ECHO_CHARS = 40


class LLMTopicModel(BaseTopicModel):
    """Modelo de tópicos basado en un LLM, con la estrategia de su prompt."""

    # `ejecutar_modelo` le pasa `carga=` (dispositivo, precisión, hilos...).
    ACEPTA_CONFIG_CARGA = True

    @classmethod
    def requiere_embeddings(cls, hiperparametros: dict[str, Any]) -> bool:
        """Si `fit`/`transform` necesitan `embeddings=`: depende de la estrategia
        del prompt (ver `ejecucion.ejecutar_modelo`). Un prompt que no se puede
        leer da False: el error aparece al construir el modelo, con su mensaje."""
        prompt = hiperparametros.get("prompt")
        try:
            estrategia = (prompt if isinstance(prompt, dict) else prompts_llm.leer(prompt))["estrategia"]
            return getattr(type(obtener_estrategia(estrategia)), "REQUIERE_EMBEDDINGS", False)
        except (LookupError, ValueError, KeyError, TypeError):
            return False

    def __init__(
        self,
        model: str,
        prompt: str | dict[str, Any],
        num_topics: int = 20,
        sample_size: int = 500,
        lote_descubrimiento: int = 20,
        lote_asignacion: int = 20,
        max_chars_per_message: int = 500,
        max_new_tokens: int = 2048,
        temperature: float = 0.0,
        seed: int | None = 42,
        prompt_format: str = "auto",
        log: JobLog | None = None,
        carga: ConfigCarga | None = None,
    ) -> None:
        """Inicializa la configuración del modelo. No carga el LLM todavía.

        Args:
            model: Id del modelo en HuggingFace Hub (ej.
                ``"Qwen/Qwen2.5-1.5B-Instruct"``).
            prompt: Id de un prompt del catálogo de `lib/prompts_llm`, o el
                prompt completo (lo que manda la exportación al cluster, que
                no tiene el catálogo). Se lee al construir y el texto queda
                guardado en el ``.pkl``. Su `estrategia` decide la forma del
                proceso.
            num_topics: Máximo de tópicos (K), sin contar "Otros". Cada
                estrategia decide si es un tope duro o una sugerencia.
            sample_size: Mensajes que se leen para descubrir tópicos. 0 = todos.
            lote_descubrimiento: Mensajes por pedido al descubrir. 1 = de a
                uno; 0 = todos en un solo pedido.
            lote_asignacion: Mensajes por pedido al asignar. 1 = de a uno;
                0 = todos en un solo pedido.
            max_chars_per_message: Cada mensaje se recorta a este largo dentro
                del prompt, para acotar su tamaño.
            max_new_tokens: Límite de la respuesta del LLM.
            temperature: 0.0 = lo más determinista posible.
            seed: Semilla para elegir la muestra de descubrimiento.
            prompt_format: ``"auto"`` (default), ``"chat"`` (modelos
                instruct) o ``"completion"`` (modelos base). En ``"auto"`` se
                usa ``"chat"`` si el modelo tiene plantilla de chat. Ver
                `llm_hf.py`.
            log: :class:`~lib.joblog.JobLog` del orquestador (opcional).
            carga: Dónde y cómo cargar el LLM (ver `ConfigCarga`). Es de la
                máquina donde corre, no del modelo: no se guarda en el ``.pkl``.

        Raises:
            ValueError: Si algún parámetro es inválido (incluido un prompt
                que no cumple el formato, o cuya estrategia no está
                implementada).
            LookupError: Si el id de prompt no está en el catálogo.
        """
        if not model:
            raise ValueError("model es obligatorio (id del modelo en HuggingFace Hub).")
        for name, value, minimum in (
            ("num_topics", num_topics, 1),
            ("sample_size", sample_size, 0),
            ("lote_descubrimiento", lote_descubrimiento, 0),
            ("lote_asignacion", lote_asignacion, 0),
            ("max_chars_per_message", max_chars_per_message, 1),
            ("max_new_tokens", max_new_tokens, 1),
        ):
            if value < minimum:
                raise ValueError(f"{name} debe ser >= {minimum}, recibió {value}.")
        if prompt_format not in PROMPT_FORMATS:
            raise ValueError(f"prompt_format debe ser uno de {PROMPT_FORMATS}, recibió {prompt_format!r}.")

        self.model = model
        self.num_topics = num_topics
        self.sample_size = sample_size
        self.lote_descubrimiento = lote_descubrimiento
        self.lote_asignacion = lote_asignacion
        self.max_chars_per_message = max_chars_per_message
        self.max_new_tokens = max_new_tokens
        self.temperature = temperature
        self.seed = seed
        self.prompt_format = prompt_format
        if isinstance(prompt, dict):
            prompts_llm.validar(prompt)
            self.prompt = prompt
        else:
            self.prompt = prompts_llm.leer(prompt)
        self.estrategia = obtener_estrategia(self.prompt["estrategia"])
        self._log: JobLog | Any = log or _null_log
        self._carga = carga

        self._generate: HFGenerator | None = None
        # Estado aprendido en fit(): se guarda en el .pkl. `estado_` es lo
        # propio de cada estrategia (ej. los candidatos de TopicGPT).
        self.topics_: list[dict[str, Any]] | None = None
        self.estado_: dict[str, Any] = {}

        self._log.info(
            "llm_init",
            model=model,
            prompt=self.prompt.get("id"),
            estrategia=self.estrategia.nombre,
            ejemplos={f: len(d["ejemplos"]) for f, d in self.prompt["fases"].items()},
            K=num_topics,
            sample_size=sample_size,
            lote_descubrimiento=lote_descubrimiento,
            lote_asignacion=lote_asignacion,
            prompt_format=prompt_format,
            **self.estrategia.describir(self),
        )

    def _config(self) -> dict[str, Any]:
        """Hiperparámetros del constructor, para serializar y restaurar."""
        return {
            "model": self.model,
            # El prompt completo, no el id: el .pkl tiene que poder cargarse
            # aunque el archivo ya no esté en el catálogo.
            "prompt": self.prompt,
            "num_topics": self.num_topics,
            "sample_size": self.sample_size,
            "lote_descubrimiento": self.lote_descubrimiento,
            "lote_asignacion": self.lote_asignacion,
            "max_chars_per_message": self.max_chars_per_message,
            "max_new_tokens": self.max_new_tokens,
            "temperature": self.temperature,
            "seed": self.seed,
            "prompt_format": self.prompt_format,
        }

    # ------------------------------------------------------------------
    # Herramientas para las estrategias
    # ------------------------------------------------------------------

    def _ask_json(self, prompt: str, examples: list[tuple[str, str]]) -> Any | None:
        """Le pasa el prompt al LLM y devuelve la respuesta ya parseada como
        JSON, o None si no se pudo parsear (se registra un warning).

        Args:
            prompt: La consigna, con los datos.
            examples: ``(entrada, respuesta)`` de los casos resueltos de la
                fase, de 0 a N.

        Los errores de carga del modelo no se atrapan: cortan el run, porque
        no se arreglan solos en el lote siguiente.
        """
        if self._generate is None:
            self._generate = HFGenerator(
                self.model, self.max_new_tokens, self.temperature, self.prompt_format, self._log,
                carga=self._carga,
            )
        # Fuera del try: un error de configuración (ej. "chat" en un modelo sin
        # plantilla) también es ValueError y no tiene que pasar por respuesta
        # inválida.
        self._generate.load()
        try:
            raw = self._generate(prompt, examples)
            self._reject_echo(raw, prompt)
            data = self._parse_json(raw)
            # Un modelo chico a veces copia la respuesta de un ejemplo en vez de
            # resolver el caso real.
            if any(data == json.loads(respuesta) for _, respuesta in examples):
                raise ValueError("la respuesta es la de un ejemplo resuelto, copiada")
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
                return merge_objects(value)
            return value
        if all(isinstance(v, dict) for v in values):
            return merge_objects(values)
        return values[0]

    def _phase(self, name: str) -> tuple[str, list[tuple[str, str]]]:
        """La consigna de una fase y sus ejemplos ``(entrada, respuesta)``."""
        phase = self.prompt["fases"][name]
        return phase["consigna"], [(e["entrada"], e["respuesta"]) for e in phase["ejemplos"]]

    def _format_messages(self, texts: Sequence[str]) -> str:
        """Mensajes numerados desde 1, en una línea cada uno y recortados."""
        return "\n".join(
            f"[{i}] {' '.join(text.split())[:self.max_chars_per_message]}"
            for i, text in enumerate(texts, start=1)
        )

    @staticmethod
    def _batches(items: list, size: int) -> list[list]:
        """`items` en lotes de `size`; con 0, todos en un solo lote."""
        if not items:
            return []
        if size == 0:
            return [items]
        return [items[i:i + size] for i in range(0, len(items), size)]

    def _sample(self, texts: list[str]) -> list[str]:
        """La muestra para descubrir: `sample_size` textos con contenido, al
        azar con `seed`. Con 0, todos (en un orden al azar)."""
        non_empty = [t for t in texts if t and t.strip()]
        size = len(non_empty) if self.sample_size == 0 else min(self.sample_size, len(non_empty))
        return random.Random(self.seed).sample(non_empty, size)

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
        """Descubre los tópicos con la estrategia del prompt. `kwargs` (por
        ejemplo `embeddings=`) se le pasan a la estrategia.

        Returns:
            self: La instancia con `topics_` cargado.

        Raises:
            ValueError: Si no hay textos con contenido o `ids` no coincide.
            RuntimeError: Si el LLM no propone ningún tópico.
        """
        texts_list = list(texts)
        self._validate_ids(ids, texts_list)
        if not any(t and t.strip() for t in texts_list):
            raise ValueError("El corpus no tiene textos con contenido. fit() necesita al menos uno.")

        self.estrategia.fit(self, texts_list, **kwargs)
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
        """Clasifica cada texto en un tópico (o en "Otros"), con la estrategia
        del prompt. `kwargs` (por ejemplo `embeddings=`) se le pasan a la
        estrategia.

        Returns:
            Matriz one-hot de forma ``(n_docs, len(topics_) + 1)``; la última
            columna es "Otros".

        Raises:
            RuntimeError: Si el modelo no ha sido entrenado.
            ValueError: Si texts está vacío o ids no coincide en longitud.
        """
        self._ensure_fitted()

        texts_list = list(texts)
        if not texts_list:
            raise ValueError("La secuencia de textos está vacía.")
        self._validate_ids(ids, texts_list)
        return self.estrategia.transform(self, texts_list, **kwargs)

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
        """Guarda la configuración, los tópicos aprendidos y el estado de la
        estrategia. No guarda el LLM: se vuelve a cargar en el primer pedido
        después de `load`.

        Raises:
            RuntimeError: Si el modelo no ha sido entrenado.
        """
        self._ensure_fitted()
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        state = {
            "config": self._config(),
            "topics_": self.topics_,
            "estado_": self.estado_,
        }
        with open(path, "wb") as f:
            pickle.dump(state, f, protocol=pickle.HIGHEST_PROTOCOL)
        self._log.info("llm_model_saved", path=str(path))

    @classmethod
    def load(
        cls, path: str | Path, log: JobLog | None = None, carga: ConfigCarga | None = None,
    ) -> LLMTopicModel:
        """Restaura un modelo guardado con `save`, listo para `transform`.

        `carga` es la de la máquina donde se infiere, que puede no ser la del
        entrenamiento.

        Raises:
            FileNotFoundError: Si el archivo no existe.
        """
        with open(Path(path), "rb") as f:
            state = pickle.load(f)  # noqa: S301
        instance = cls(**state["config"], log=log, carga=carga)
        instance.topics_ = state["topics_"]
        instance.estado_ = state["estado_"]
        instance._log.info("llm_model_loaded", path=str(path))
        return instance
