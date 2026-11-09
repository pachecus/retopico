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
- `BDPModel`: Biterm Dirichlet Process (no paramétrico).
- `LLMTopicModel`: tópicos descubiertos y asignados por un LLM (estilo TopicGPT).
- `LLMDosModelosTopicModel`: TopicGPT con un LLM para descubrir y otro para asignar.
- `BERTopicModel`: BERTopic, con embeddings precalculados.
- `LDAModel`: Latent Dirichlet Allocation.
- `GSDMMModel`: GSDMM, un tópico por documento.
- `ETMModel`: Embedded Topic Model.
"""

from .base import BaseTopicModel
from .bdp import BDPModel
from .bertopic_model import BERTopicModel
from .btm import BTMModel
from .etm import ETMModel
from .gsdmm import GSDMMModel
from .lda import LDAModel
from .llm import LLMTopicModel
from .llm_dos_modelos import LLMDosModelosTopicModel
from .registro import MODELOS, ModeloNoRegistrado, obtener_clase

__all__ = [
    "BaseTopicModel",
    "BDPModel",
    "BERTopicModel",
    "BTMModel",
    "ETMModel",
    "GSDMMModel",
    "LDAModel",
    "LLMDosModelosTopicModel",
    "LLMTopicModel",
    "MODELOS",
    "ModeloNoRegistrado",
    "obtener_clase",
]

