"""Procesamiento de lenguaje natural: limpieza, embeddings y tópicos.

Arranca por la limpieza. `pipeline.aplicar()` encadena los pasos de `steps/`,
cada uno con la firma `(texto: str, params: dict) -> str` — misma entrada,
misma salida, para poder agregar o reordenar pasos sin tocar los demás.
Embeddings y generación de tópicos todavía no tienen módulo (ver README.md).
"""

from .pipeline import aplicar, desde_pasos_db
from .steps import disponibles, obtener

__all__ = ["aplicar", "desde_pasos_db", "disponibles", "obtener"]
