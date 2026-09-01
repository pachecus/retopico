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
- `BTMModel`: Biterm Topic Model (optimizado para textos cortos como posts y comentarios).
"""

from .base import BaseTopicModel
from .btm import BTMModel

__all__ = ["BaseTopicModel", "BTMModel"]

