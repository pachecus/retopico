"""
Evaluación de tópicos. Librería pura: no toca la base.

El orquestador de procesamiento arma un `EvaluationInput` con `crud`, llama a
`evaluate` y guarda lo que devuelve en `evaluation.results_ev`. Ver el README.
"""

from .input import EvaluationInput, Topic, build_topic, parse_topic_name
from .manager import InvalidResult, error_result, evaluate, requirements
from .methods import MethodNotRegistered, available

__all__ = [
    "EvaluationInput",
    "InvalidResult",
    "MethodNotRegistered",
    "Topic",
    "available",
    "build_topic",
    "error_result",
    "evaluate",
    "parse_topic_name",
    "requirements",
]
