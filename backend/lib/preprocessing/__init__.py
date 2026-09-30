"""Limpieza de texto: los pasos de un pipeline de preprocesamiento.
 `pipeline.apply()` encadena los pasos de `steps/`,
cada uno con la firma `(text: str, params: dict) -> str`: misma entrada,
misma salida, para poder agregar o reordenar pasos sin tocar los demás.
Los embeddings y los modelos de tópicos están en `lib/nlp_processor`.
"""

from .pipeline import apply, from_db_steps, from_file_steps
from .steps import available, get

__all__ = ["apply", "from_db_steps", "from_file_steps", "available", "get"]
