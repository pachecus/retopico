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
- `ETMModel`: Embedded Topic Model.
"""

from .base import BaseTopicModel
from .bertopic_model import BERTopicModel
from .btm import BTMModel
from .etm import ETMModel
from .registro import MODELOS, ModeloNoRegistrado, obtener_clase

__all__ = [
    "BaseTopicModel", "BERTopicModel", "BTMModel", "ETMModel", "MODELOS", "ModeloNoRegistrado",
    "obtener_clase",
]

