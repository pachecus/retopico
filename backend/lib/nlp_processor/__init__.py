"""
nlp_processor — Librería de Procesamiento de Lenguaje Natural y Modelado de Tópicos
===================================================================================
Librería matemática pura encargada de modelos de tópicos
(BTM, BERTopic, ETM, LLM estilo TopicGPT, etc.) bajo la interfaz BaseTopicModel.

Diseño y desacoplamiento:
-------------------------
- Esta librería NO interactúa directamente con la base de datos (MariaDB) ni con
  SQLAlchemy.
- Opera exclusivamente con estructuras de datos en memoria (listas, arrays de NumPy,
  DataFrames, diccionarios).
- La extracción de datos desde la BD, el filtrado por snapshot/fechas y la persistencia
  de los resultados en las tablas correspondientes son responsabilidad del orquestador
  de procesamiento (`backend/orchestrators/processing/`).
"""

from .ejecucion import (
    ConfigCarga, ConfigEjecucion, ConfigEmbeddings, ResultadoModelo, ejecutar_modelo,
    ruta_artefacto, separar_config,
)
from .embeddings import (
    Embeddings, ErrorDeEmbeddings, SentenceTransformerEncoder, cargar_embeddings,
    embeddings_para_ids, generar_embeddings,
)
from .models import (
    MODELOS,
    BaseTopicModel,
    BDPModel,
    BERTopicModel,
    BTMModel,
    ETMModel,
    GSDMMModel,
    LDAModel,
    LLMDosModelosTopicModel,
    LLMTopicModel,
    ModeloNoRegistrado,
    obtener_clase,
)
from .resultado import Asignaciones, normalizar_asignaciones

__all__ = [
    "Asignaciones", "BaseTopicModel", "BDPModel", "BERTopicModel", "BTMModel", "ConfigCarga", "ConfigEjecucion",
    "ConfigEmbeddings", "ETMModel", "Embeddings",
    "ErrorDeEmbeddings", "GSDMMModel", "LDAModel", "LLMDosModelosTopicModel", "LLMTopicModel", "MODELOS", "ModeloNoRegistrado", "ResultadoModelo",
    "SentenceTransformerEncoder", "cargar_embeddings", "ejecutar_modelo",
    "embeddings_para_ids", "generar_embeddings", "normalizar_asignaciones",
    "obtener_clase", "ruta_artefacto", "separar_config",
]

