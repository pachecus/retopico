"""
nlp_processor — Librería de Procesamiento de Lenguaje Natural y Modelado de Tópicos
===================================================================================
Librería matemática pura encargada de:
1. Modelos de tópicos (BTM, BERTopic, LDA, etc.) bajo la interfaz BaseTopicModel.
2. Preprocesamiento y limpieza de texto (en desarrollo).
3. Evaluación de tópicos y métricas de coherencia (en desarrollo).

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

from .models import BaseTopicModel, BTMModel, MODELOS, ModeloNoRegistrado, obtener_clase

__all__ = ["BaseTopicModel", "BTMModel", "MODELOS", "ModeloNoRegistrado", "obtener_clase"]

