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
- `LDAModel`: Latent Dirichlet Allocation.
"""

from .base import BaseTopicModel
from .bertopic_model import BERTopicModel
from .btm import BTMModel
from .lda import LDAModel
from .registro import MODELOS, ModeloNoRegistrado, obtener_clase

__all__ = [
    "BaseTopicModel",
    "BERTopicModel",
    "BTMModel",
    "LDAModel",
    "MODELOS",
    "ModeloNoRegistrado",
    "obtener_clase",
]

