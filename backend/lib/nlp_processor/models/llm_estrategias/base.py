"""
Interfaz de una estrategia del modelo LLM
=========================================
Una estrategia es la forma del proceso: qué pedidos se le hacen al LLM, en qué
orden y con qué consignas. `LLMTopicModel` le delega `fit` y `transform`, y le
presta sus herramientas: pedir JSON al LLM con las defensas (`_ask_json`), la
consigna y los ejemplos de una fase (`_phase`), numerar mensajes
(`_format_messages`), armar lotes (`_batches`), elegir la muestra (`_sample`),
los hiperparámetros y el log.

Para sumar una estrategia: una clase en un archivo de esta carpeta, su nombre
en el registro de `__init__.py`, y su contrato (fases y variables) en
`lib/prompts_llm.ESTRATEGIAS`, para que se puedan validar sus prompts.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import TYPE_CHECKING, Any

import numpy as np
from numpy.typing import NDArray

if TYPE_CHECKING:
    from ..llm import LLMTopicModel


class Estrategia(ABC):
    """Una forma de descubrir tópicos y asignar mensajes con un LLM.

    Si necesita los embeddings de los mensajes, declara
    `REQUIERE_EMBEDDINGS = True`: `ejecutar_modelo` los calcula y los pasa como
    `embeddings=` (una matriz, una fila por texto) a `fit` y `transform`.
    """

    nombre: str
    REQUIERE_EMBEDDINGS = False

    @abstractmethod
    def fit(self, modelo: LLMTopicModel, textos: list[str], **kwargs: Any) -> None:
        """Descubre los tópicos sobre `textos`.

        Deja en `modelo.topics_` la lista final, cada uno con ``name``,
        ``description`` y ``keywords``, y en `modelo.estado_` lo que la
        estrategia necesite guardar en el ``.pkl`` (por ejemplo, los
        candidatos de TopicGPT).

        Raises:
            RuntimeError: Si el LLM no devuelve ningún tópico usable.
        """

    @abstractmethod
    def transform(self, modelo: LLMTopicModel, textos: list[str], **kwargs: Any) -> NDArray[np.floating]:
        """Asigna cada texto a un tópico de `modelo.topics_` o a "Otros".

        Returns:
            Matriz one-hot ``(len(textos), len(modelo.topics_) + 1)``; la última
            columna es "Otros".
        """

    def describir(self, modelo: LLMTopicModel) -> dict[str, Any]:
        """Lo que conviene dejar en el log al arrancar. Por defecto, nada."""
        return {}
