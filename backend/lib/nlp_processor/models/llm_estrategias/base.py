"""
Interfaz de una estrategia del modelo LLM: qué pedidos se le hacen al LLM y en
qué orden. `LLMTopicModel` le delega `fit` y `transform` y le presta sus
herramientas (`_ask_json`, `_phase`, `_format_messages`, `_batches`, `_sample`).

Para sumar una: una clase en esta carpeta, su nombre en el registro de
`__init__.py` y su contrato (fases y variables) en `lib/prompts_llm.ESTRATEGIAS`.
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
        """Deja en `modelo.topics_` la lista final (cada tópico con ``name``,
        ``description`` y ``keywords``) y en `modelo.estado_` lo que la
        estrategia necesite guardar en el ``.pkl``. Levanta RuntimeError si el
        LLM no devuelve ningún tópico usable."""

    @abstractmethod
    def transform(self, modelo: LLMTopicModel, textos: list[str], **kwargs: Any) -> NDArray[np.floating]:
        """Matriz one-hot ``(len(textos), len(modelo.topics_) + 1)``; la última
        columna es "Otros"."""

    def describir(self, modelo: LLMTopicModel) -> dict[str, Any]:
        """Lo que conviene dejar en el log al arrancar. Por defecto, nada."""
        return {}
