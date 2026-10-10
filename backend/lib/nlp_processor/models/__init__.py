"""
Módulo de Modelos de Tópicos (nlp_processor.models)
===================================================
Propósito:
----------
Contiene las implementaciones de los diferentes algoritmos de Topic Modeling.
Todos los modelos extienden de `BaseTopicModel` para garantizar una interfaz
uniforme e interoperable.

Modelos disponibles:
--------------------
- `BaseTopicModel`: Interfaz abstracta común.
- `BTMModel`: Biterm Topic Model.
- `BERTopicModel`: BERTopic, con embeddings precalculados.
- `GeminiTopicModel`: Topic Modeling generativo con Google Gemini.
"""

from .base import BaseTopicModel
from .bertopic_model import BERTopicModel
from .btm import BTMModel
from .gemini_model import GeminiTopicModel
from .registro import MODELOS, ModeloNoRegistrado, obtener_clase

__all__ = [
    "BaseTopicModel",
    "BERTopicModel",
    "BTMModel",
    "GeminiTopicModel",
    "MODELOS",
    "ModeloNoRegistrado",
    "obtener_clase",
]

