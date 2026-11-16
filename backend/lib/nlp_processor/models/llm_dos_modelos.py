"""
LLM Topic Model con dos LLM: el mismo `LLMTopicModel` con la estrategia
`topicgpt`, pero un LLM descubre y consolida los tópicos (`fit`) y otro asigna
cada mensaje (`transform`). Cada uno tiene su modelo y su proveedor, así que se
puede, por ejemplo, descubrir con Gemini y asignar con un modelo local.

Todo lo demás (el prompt, los lotes, `num_topics`, las palabras clave, la carga
y los parámetros de generación) es igual y compartido por los dos. Lo que
cambia es qué generador responde cada pedido:

- `fit`: el de descubrimiento. Al terminar se suelta, para que su memoria se
  libere antes de cargar el de asignación.
- `transform`: el de asignación. Una inferencia posterior con el ``.pkl`` solo
  carga este.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Sequence

import numpy as np
from numpy.typing import NDArray

from lib import prompts_llm

from .llm import PROVEEDORES, LLMTopicModel

if TYPE_CHECKING:
    from lib.joblog import JobLog

    from ..ejecucion import ConfigCarga
    from .llm_gemini import GeminiGenerator
    from .llm_hf import HFGenerator


# La única estrategia que admite: la que separa el descubrimiento y la
# consolidación (`fit`) de la asignación (`transform`).
ESTRATEGIA = "topicgpt"


class LLMDosModelosTopicModel(LLMTopicModel):
    """TopicGPT con un LLM para descubrir y consolidar y otro para asignar."""

    def __init__(
        self,
        model_descubrimiento: str,
        model_asignacion: str,
        prompt: str | dict[str, Any],
        proveedor_descubrimiento: str = "huggingface",
        proveedor_asignacion: str = "huggingface",
        log: JobLog | None = None,
        carga: ConfigCarga | None = None,
        **kwargs: Any,
    ) -> None:
        """Los parámetros de `LLMTopicModel`, salvo `model` y `proveedor`, que
        van uno por fase. No carga ningún LLM todavía.

        Args:
            model_descubrimiento, proveedor_descubrimiento: Quién descubre y
                consolida los tópicos en `fit`.
            model_asignacion, proveedor_asignacion: Quién asigna los mensajes
                en `transform`.
            prompt: Id de un prompt del catálogo o el prompt completo. Su
                estrategia tiene que ser ``topicgpt``.
            **kwargs: Los demás parámetros de `LLMTopicModel` (``num_topics``,
                ``lote_asignacion``, ``prompt_format``, ...), compartidos por
                los dos LLM.

        Raises:
            ValueError: Parámetro inválido, o un prompt de otra estrategia.
            LookupError: El id de prompt no está en el catálogo.
        """
        if not model_asignacion:
            raise ValueError("model_asignacion es obligatorio (id del modelo en HuggingFace Hub o de Gemini).")
        if proveedor_asignacion not in PROVEEDORES:
            raise ValueError(
                f"proveedor_asignacion debe ser uno de {PROVEEDORES}, recibió {proveedor_asignacion!r}."
            )
        # Se valida antes de construir: así no queda en el log un `llm_init` de
        # un modelo que no va a correr.
        if isinstance(prompt, dict):
            prompts_llm.validar(prompt)
        else:
            prompt = prompts_llm.leer(prompt)
        if prompt["estrategia"] != ESTRATEGIA:
            raise ValueError(
                f"El modelo con dos LLM solo admite prompts de estrategia {ESTRATEGIA!r}; "
                f"{prompt.get('id')!r} es de {prompt['estrategia']!r}."
            )
        # Antes de `super().__init__`, que ya los necesita para avisar de los
        # parámetros que no usa ningún proveedor (`_proveedores`).
        self.model_asignacion = model_asignacion
        self.proveedor_asignacion = proveedor_asignacion
        self._generador_asignacion: HFGenerator | GeminiGenerator | None = None

        # `model` y `proveedor` de la clase base son los del descubrimiento.
        super().__init__(
            model=model_descubrimiento, prompt=prompt, proveedor=proveedor_descubrimiento,
            log=log, carga=carga, **kwargs,
        )
        self._log.info(
            "llm_dos_modelos",
            model_descubrimiento=self.model,
            proveedor_descubrimiento=self.proveedor,
            model_asignacion=model_asignacion,
            proveedor_asignacion=proveedor_asignacion,
        )

    @property
    def model_descubrimiento(self) -> str:
        return self.model

    @property
    def proveedor_descubrimiento(self) -> str:
        return self.proveedor

    def _proveedores(self) -> set[str]:
        return {self.proveedor, self.proveedor_asignacion}

    def _config(self) -> dict[str, Any]:
        config = super()._config()
        config.pop("model")
        config.pop("proveedor")
        return {
            "model_descubrimiento": self.model,
            "model_asignacion": self.model_asignacion,
            "proveedor_descubrimiento": self.proveedor,
            "proveedor_asignacion": self.proveedor_asignacion,
            **config,
        }

    def fit(
        self,
        texts: Sequence[str],
        ids: Sequence[int] | None = None,
        **kwargs: Any,
    ) -> LLMDosModelosTopicModel:
        """Descubre y consolida con el LLM de descubrimiento."""
        # Con `_generate` en None, `_ask_json` crea el de `model`/`proveedor`,
        # que son los del descubrimiento.
        self._generate = None
        try:
            return super().fit(texts, ids, **kwargs)
        finally:
            # Sin referencias se libera: con un modelo local son varios GB que
            # no tienen que convivir con los del de asignación.
            self._generate = None
            self._soltar_cache_descubrimiento()

    def _soltar_cache_descubrimiento(self) -> None:
        """Vacía el caché de `llm_hf` si tiene el modelo local de descubrimiento
        y la asignación usa otro. El caché solo descarta el viejo después de
        cargar el nuevo, así que sin esto los dos estarían en memoria a la vez
        mientras carga el de asignación. Si es el mismo, se deja: se reusa."""
        mismo = (self.proveedor_asignacion, self.model_asignacion) == (self.proveedor, self.model)
        if self.proveedor == "huggingface" and not mismo:
            from .llm_hf import _load_local_model

            _load_local_model.cache_clear()

    def transform(
        self,
        texts: Sequence[str],
        ids: Sequence[int] | None = None,
        **kwargs: Any,
    ) -> NDArray[np.floating]:
        """Asigna con el LLM de asignación, de a `lote_asignacion` mensajes."""
        if self._generador_asignacion is None:
            self._generador_asignacion = self._nuevo_generador(
                self.model_asignacion, self.proveedor_asignacion,
            )
        self._generate = self._generador_asignacion
        try:
            return super().transform(texts, ids, **kwargs)
        finally:
            self._generate = None
