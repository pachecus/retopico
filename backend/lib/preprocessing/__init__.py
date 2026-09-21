"""Procesamiento de lenguaje natural: limpieza, embeddings y tópicos.

Arranca por la limpieza. `pipeline.apply()` encadena los pasos de `steps/`,
cada uno con la firma `(text: str, params: dict) -> str`: misma entrada,
misma salida, para poder agregar o reordenar pasos sin tocar los demás.
Embeddings y generación de tópicos todavía no tienen módulo (ver README.md).
"""

from .pipeline import apply, from_db_steps, from_file_steps
from .steps import available, get

__all__ = ["apply", "from_db_steps", "from_file_steps", "available", "get"]
