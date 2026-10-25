"""
Embeddings de documentos
========================
Calcular embeddings de textos con un modelo de HuggingFace y guardarlos como
archivos `.npy`, retomables y reutilizables. Ver `almacen.py`.

Los embeddings **no son parte del preprocesamiento** ni se guardan en la base: son
un artefacto de la ejecución de un modelo (BERTopic los necesita como entrada).
"""

from .almacen import (
    Embeddings,
    Encoder,
    ErrorDeEmbeddings,
    cargar_embeddings,
    directorio_compartido,
    embeddings_para_ids,
    generar_embeddings,
)
from .encoder_hf import SentenceTransformerEncoder

__all__ = [
    "Embeddings",
    "Encoder",
    "ErrorDeEmbeddings",
    "SentenceTransformerEncoder",
    "cargar_embeddings",
    "directorio_compartido",
    "embeddings_para_ids",
    "generar_embeddings",
]
