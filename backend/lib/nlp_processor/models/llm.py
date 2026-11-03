"""
LLM Topic Model: en vez de estimar distribuciones de palabras (BTM, LDA), le
pide a un LLM que lea los mensajes, proponga tópicos y clasifique cada mensaje.
Cumple `BaseTopicModel`.

Qué se le dice lo define el prompt (`lib/prompts_llm`); con qué forma, la
estrategia del prompt (`llm_estrategias/`), que hace el `fit` y el `transform`;
de a cuánto, `lote_descubrimiento`, `lote_asignacion` y `sample_size`. Esta
clase valida los parámetros, guarda y carga, y le presta a la estrategia las
herramientas comunes.

Quién responde lo define `proveedor`: un modelo local de HuggingFace (`llm_hf.py`)
o Gemini por su API (`llm_gemini.py`). Los dos reciben la misma consigna y los
mismos ejemplos, así que un mismo prompt sirve para comparar los dos.

Diferencias con BTM:
- La asignación es dura: la matriz de `transform` es one-hot.
- Siempre hay un tópico más, "Otros", en la última columna.
- Las palabras clave las escribe el LLM, sin pesos (todas valen 1.0), y alguna
  puede no aparecer en los mensajes. Con ``palabras_clave="ctfidf"`` salen en
  cambio de los mensajes asignados a cada tópico, con su peso c-TF-IDF.
- No es determinista del todo, ni con `temperature=0`. Lo entrenado (la lista
  de tópicos) queda fijo en el `.pkl`.

Adaptado de TopicGPT (Pham et al., NAACL 2024).
"""

from __future__ import annotations

import json
import pickle
import random
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable, Sequence

import numpy as np
from numpy.typing import NDArray

from lib import prompts_llm

from ._ctfidf import ctfidf_keywords
from ._stopwords import leer_stopwords
from .base import BaseTopicModel, sin_log
from .llm_estrategias import obtener as obtener_estrategia
from .llm_estrategias.comun import OTHER_TOPIC_NAME, merge_objects
from .llm_gemini import GeminiGenerator
from .llm_hf import PROMPT_FORMATS, HFGenerator

if TYPE_CHECKING:
    from lib.joblog import JobLog

    from ..ejecucion import ConfigCarga


# Largo mínimo de una línea de la consigna para que, si aparece tal cual en la
# respuesta, se la tome como eco del prompt. Más corto daría falsos positivos
# con nombres de tópicos o mensajes breves.
_MIN_ECHO_CHARS = 40

# Quién responde: un modelo local de HuggingFace o Gemini por su API.
PROVEEDORES = ("huggingface", "gemini")

# De dónde salen las palabras clave: las que da el prompt (el LLM o, en TopicGPT,
# las copiadas de los mensajes), o c-TF-IDF sobre los mensajes asignados.
PALABRAS_CLAVE = ("llm", "ctfidf")

# Cuántas palabras se guardan por tópico con c-TF-IDF. `get_topics` corta después.
_CTFIDF_TOP_N = 30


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
        max_new_tokens: int | None = 2048,
        temperature: float = 0.0,
        seed: int | None = 42,
        prompt_format: str = "auto",
        proveedor: str = "huggingface",
        pausa_segundos: float | None = None,
        palabras_clave: str = "llm",
        stopwords_archivo: str | None = None,
        min_df: int = 1,
        log: JobLog | None = None,
        carga: ConfigCarga | None = None,
    ) -> None:
        """No carga el LLM todavía.

        Args:
            model: Id del modelo: en HuggingFace Hub, o de Gemini (ej.
                ``gemini-flash-lite-latest``) con ``proveedor="gemini"``.
            prompt: Id de un prompt del catálogo, o el prompt completo (lo que
                manda la exportación al cluster, que no tiene el catálogo). El
                texto queda guardado en el ``.pkl``.
            num_topics: Máximo de tópicos (K), sin contar "Otros". Cada
                estrategia decide si es un tope duro o una sugerencia.
            sample_size: Mensajes que se leen para descubrir. 0 = todos.
            lote_descubrimiento, lote_asignacion: Mensajes por pedido. 1 = de
                a uno; 0 = todos en un solo pedido.
            max_chars_per_message: Recorte de cada mensaje dentro del prompt.
            max_new_tokens: Límite de la respuesta. ``None`` = el máximo que
                admita el modelo: Gemini usa el suyo (no se manda nada) y con
                HuggingFace es lo que queda del contexto después del prompt.
            prompt_format: ``"auto"``, ``"chat"`` o ``"completion"`` (ver
                `llm_hf.py`). Sólo con HuggingFace.
            proveedor: ``"huggingface"`` (un modelo local) o ``"gemini"`` (la
                API de Google; ver `llm_gemini.py`).
            pausa_segundos: Pausa entre pedidos a Gemini, para no pasar la cuota
                por minuto. ``None`` usa la del nivel gratuito. Sólo con Gemini.
            palabras_clave: ``"llm"`` (las del prompt) o ``"ctfidf"`` (al terminar
                cada `transform`, c-TF-IDF sobre los mensajes asignados a cada
                tópico; "Otros" cuenta para el IDF pero no recibe palabras).
            stopwords_archivo: Listas de stopwords (nombres de archivo en
                `DIRECTORIO_STOPWORDS`, separados por comas) que no pueden ser
                palabra clave. ``None`` o ``""`` no saca ninguna. Sólo con
                ``"ctfidf"``.
            min_df: En cuántos tópicos (no mensajes) tiene que aparecer una
                palabra para ser palabra clave. Sólo con ``"ctfidf"``.
            carga: Dónde y cómo cargar el LLM. Es de la máquina, no del
                modelo: no se guarda en el ``.pkl``. Sólo con HuggingFace.

        Raises:
            ValueError: Parámetro inválido, incluido un prompt que no cumple el
                formato o cuya estrategia no está implementada.
            LookupError: El id de prompt no está en el catálogo.
            FileNotFoundError: Una lista de `stopwords_archivo` no existe.

        ``""`` en `stopwords_archivo` vale lo mismo que ``None`` porque el
        formulario de instancias del frontend no deja un campo en nulo.
        """
        if not model:
            raise ValueError("model es obligatorio (id del modelo en HuggingFace Hub o de Gemini).")
        for name, value, minimum in (
            ("num_topics", num_topics, 1),
            ("sample_size", sample_size, 0),
            ("lote_descubrimiento", lote_descubrimiento, 0),
            ("lote_asignacion", lote_asignacion, 0),
            ("max_chars_per_message", max_chars_per_message, 1),
            ("max_new_tokens", max_new_tokens, 1),
            ("min_df", min_df, 1),
        ):
            if value is None and name == "max_new_tokens":
                continue
            if value < minimum:
                raise ValueError(f"{name} debe ser >= {minimum}, recibió {value}.")
        if prompt_format not in PROMPT_FORMATS:
            raise ValueError(f"prompt_format debe ser uno de {PROMPT_FORMATS}, recibió {prompt_format!r}.")
        if proveedor not in PROVEEDORES:
            raise ValueError(f"proveedor debe ser uno de {PROVEEDORES}, recibió {proveedor!r}.")
        if pausa_segundos is not None and pausa_segundos < 0:
            raise ValueError(f"pausa_segundos debe ser >= 0, recibió {pausa_segundos}.")
        if palabras_clave not in PALABRAS_CLAVE:
            raise ValueError(f"palabras_clave debe ser uno de {PALABRAS_CLAVE}, recibió {palabras_clave!r}.")
        stopwords_archivo = stopwords_archivo or None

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
        self.proveedor = proveedor
        self.pausa_segundos = pausa_segundos
        self.palabras_clave = palabras_clave
        self.stopwords_archivo = stopwords_archivo
        self.min_df = min_df
        self._stopwords = (
            sorted({
                word
                for archivo in stopwords_archivo.split(",") if archivo.strip()
                for word in leer_stopwords(archivo.strip())
            })
            if stopwords_archivo and palabras_clave == "ctfidf" else None
        )
        if isinstance(prompt, dict):
            prompts_llm.validar(prompt)
            self.prompt = prompt
        else:
            self.prompt = prompts_llm.leer(prompt)
        self.estrategia = obtener_estrategia(self.prompt["estrategia"])
        self._log: JobLog | Any = log or sin_log
        self._carga = carga

        self._generate: HFGenerator | GeminiGenerator | None = None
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
            proveedor=proveedor,
            palabras_clave=palabras_clave,
            **self.estrategia.describir(self),
        )
        self._avisar_parametros_ignorados()

    def _avisar_parametros_ignorados(self) -> None:
        """Cada proveedor usa sus parámetros: si la instancia trae los del otro, se
        avisa en vez de ignorarlos callado."""
        if self.proveedor == "gemini":
            from ..ejecucion import ConfigCarga

            ignorados = ["prompt_format"] if self.prompt_format != "auto" else []
            # `hilos` no cuenta: en el cluster lo pone siempre el ejecutor, con los
            # núcleos de SLURM, aunque la instancia no lo pida.
            por_defecto = ConfigCarga()
            if self._carga is not None and (
                self._carga.dispositivo, self._carga.precision, self._carga.trust_remote_code,
            ) != (por_defecto.dispositivo, por_defecto.precision, por_defecto.trust_remote_code):
                ignorados.append("dispositivo, precision y trust_remote_code")
        else:
            ignorados = ["pausa_segundos"] if self.pausa_segundos is not None else []
        if self.palabras_clave != "ctfidf" and (self.stopwords_archivo or self.min_df != 1):
            ignorados.append("stopwords_archivo y min_df (son de palabras_clave=ctfidf)")
        if ignorados:
            self._log.warning(
                "llm_parametros_ignorados", proveedor=self.proveedor, parametros=ignorados,
                detail="Ese proveedor no los usa.",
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
            "proveedor": self.proveedor,
            "pausa_segundos": self.pausa_segundos,
            "palabras_clave": self.palabras_clave,
            "stopwords_archivo": self.stopwords_archivo,
            "min_df": self.min_df,
        }

    # ------------------------------------------------------------------
    # Herramientas para las estrategias
    # ------------------------------------------------------------------

    def _ask_json(
        self,
        prompt: str,
        examples: list[tuple[str, str]],
        max_new_tokens: int | None = None,
        is_copy: Callable[[Any], bool] | None = None,
    ) -> Any | None:
        """La respuesta del LLM parseada como JSON, o None si no se pudo (queda
        un warning). Los errores de carga del modelo no se atrapan: cortan el
        run, porque no se arreglan solos en el lote siguiente. `max_new_tokens`
        achica el límite de la respuesta cuando se sabe que es corta.

        Un modelo chico a veces copia la respuesta de un ejemplo en vez de
        resolver el caso real. Si la respuesta es la de un ejemplo (o `is_copy`
        dice que lo parece), se vuelve a pedir sin ejemplos: repetir el mismo
        pedido no sirve, porque con `temperature=0` da la misma respuesta. Lo
        que salga sin ejemplos se acepta, aunque coincida: ya no hay qué copiar.
        """
        if self._generate is None:
            if self.proveedor == "gemini":
                self._generate = GeminiGenerator(
                    self.model, self.max_new_tokens, self.temperature, self._log,
                    pausa_segundos=self.pausa_segundos, seed=self.seed,
                )
            else:
                self._generate = HFGenerator(
                    self.model, self.max_new_tokens, self.temperature, self.prompt_format, self._log,
                    carga=self._carga,
                )
        # Fuera del try de `_ask_once`: un error de configuración (ej. "chat" en
        # un modelo sin plantilla) también es ValueError y no tiene que pasar
        # por respuesta inválida.
        self._generate.load()
        data = self._ask_once(prompt, examples, max_new_tokens)
        if examples and data is not None and (
            any(data == json.loads(respuesta) for _, respuesta in examples)
            or (is_copy is not None and is_copy(data))
        ):
            self._log.warning("llm_copied_example", detail="Se vuelve a pedir sin ejemplos.")
            data = self._ask_once(prompt, [], max_new_tokens)
        return data

    def _ask_once(
        self, prompt: str, examples: list[tuple[str, str]], max_new_tokens: int | None,
    ) -> Any | None:
        try:
            raw = self._generate(prompt, examples, max_new_tokens=max_new_tokens)
            self._reject_echo(raw, prompt)
            return self._parse_json(raw)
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
        # Una respuesta es un objeto o una lista de objetos. Lo demás es texto que
        # pasa por JSON: el `[1]` de "el mensaje [1] habla de...", un número suelto.
        answers = [
            v for v in values
            if isinstance(v, dict) or (isinstance(v, list) and any(isinstance(x, dict) for x in v))
        ]
        if not answers:
            return values[0]
        if len(answers) == 1:
            value = answers[0]
            if isinstance(value, list) and value and all(LLMTopicModel._is_fragment(v) for v in value):
                return merge_objects(value)
            return value
        if all(isinstance(v, dict) for v in answers):
            return merge_objects(answers)
        return answers[0]

    @staticmethod
    def _is_fragment(value: Any) -> bool:
        """Si `value` es un pedazo de una respuesta partida en objetos de una clave:
        una asignación (``{"3": 1}``) o un envoltorio (``{"topics": [...]}``). Un
        tópico con una sola clave (``{"name": "Fútbol"}``) no lo es: unirlos con
        los demás perdería la lista."""
        if not isinstance(value, dict) or len(value) != 1:
            return False
        ((key, inner),) = value.items()
        return str(key).strip().isdigit() or isinstance(inner, (list, dict))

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
        """Descubre los tópicos con la estrategia del prompt, que recibe `kwargs`.

        Raises:
            ValueError: No hay textos con contenido, o `ids` no coincide.
            RuntimeError: El LLM no propone ningún tópico.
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
        """Clasifica cada texto con la estrategia del prompt, que recibe `kwargs`.

        Con ``palabras_clave="ctfidf"``, además, recalcula las palabras clave de
        cada tópico con estos textos y su asignación.

        Returns:
            Matriz one-hot ``(n_docs, len(topics_) + 1)``; la última columna
            es "Otros".
        """
        self._ensure_fitted()

        texts_list = list(texts)
        if not texts_list:
            raise ValueError("La secuencia de textos está vacía.")
        self._validate_ids(ids, texts_list)
        matrix = self.estrategia.transform(self, texts_list, **kwargs)
        if self.palabras_clave == "ctfidf":
            self._set_ctfidf_keywords(texts_list, matrix)
        return matrix

    def _set_ctfidf_keywords(self, texts: list[str], matrix: NDArray[np.floating]) -> None:
        """Pone en cada tópico las palabras c-TF-IDF de los textos que se le
        asignaron. "Otros" es un grupo más: lo genérico pesa menos en todos. Un
        tópico sin mensajes conserva las palabras que tenía."""
        columns = np.asarray(matrix).argmax(axis=1)
        groups: list[list[str]] = [[] for _ in range(len(self.topics_) + 1)]
        for text, column in zip(texts, columns):
            if text and text.strip():
                groups[column].append(text)
        keywords = ctfidf_keywords(groups, _CTFIDF_TOP_N, self._stopwords, self.min_df)
        sin_palabras = []
        for topic, words in zip(self.topics_, keywords):
            if words:
                topic["keywords"] = [w for w, _ in words]
                topic["keyword_weights"] = [p for _, p in words]
            else:
                sin_palabras.append(topic["name"])
        self._log.info(
            "llm_ctfidf_keywords",
            topics=len(self.topics_),
            docs_por_topico=[len(g) for g in groups],
            sin_palabras=sin_palabras,
        )

    def get_topics(self, top_n: int = 10) -> list[dict[str, Any]]:
        """Los tópicos finales más "Otros", en el orden de las columnas de
        `transform`. El peso de cada palabra (`keyword_weights`) es su c-TF-IDF
        con ``palabras_clave="ctfidf"``; si no, en cuántos lotes del
        descubrimiento apareció, si salió de los mensajes, o 1.0 si la escribió
        el LLM."""
        self._ensure_fitted()
        topics = [
            {
                "topic_id": i,
                "words": list(zip(
                    topic["keywords"][:top_n],
                    topic.get("keyword_weights") or [1.0] * len(topic["keywords"]),
                )),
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
            # Es el grupo sin tópico: la evaluación lo deja fuera de los promedios.
            "is_outlier": True,
        })
        return topics

    # ------------------------------------------------------------------
    # Serialización
    # ------------------------------------------------------------------

    def save(self, path: str | Path) -> None:
        """Guarda la configuración, los tópicos y el estado de la estrategia.
        No guarda el LLM: se vuelve a cargar en el primer pedido."""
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
        """Restaura un modelo guardado con `save`. `carga` es la de la máquina
        donde se infiere, que puede no ser la del entrenamiento."""
        with open(Path(path), "rb") as f:
            state = pickle.load(f)  # noqa: S301
        instance = cls(**state["config"], log=log, carga=carga)
        instance.topics_ = state["topics_"]
        instance.estado_ = state["estado_"]
        instance._log.info("llm_model_loaded", path=str(path))
        return instance
