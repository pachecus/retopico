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
- `LLMTopicModel`: tópicos descubiertos y asignados por un LLM (estilo TopicGPT).
"""

from .base import BaseTopicModel
from .btm import BTMModel
from .llm import LLMTopicModel
from .registro import MODELOS, ModeloNoRegistrado, obtener_clase

__all__ = ["BaseTopicModel", "BTMModel", "LLMTopicModel", "MODELOS", "ModeloNoRegistrado", "obtener_clase"]

