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
"""

from .base import BaseTopicModel
from .btm import BTMModel
from .registro import MODELOS, ModeloNoRegistrado, obtener_clase

__all__ = ["BaseTopicModel", "BTMModel", "MODELOS", "ModeloNoRegistrado", "obtener_clase"]

