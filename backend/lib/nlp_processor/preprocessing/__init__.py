"""
Módulo de Preprocesamiento de Texto (nlp_processor.preprocessing)
==================================================================
Propósito:
----------
Contiene las transformaciones de limpieza y normalización de texto previas al
modelado o cálculo de embeddings.

Responsabilidades previstas:
----------------------------
- Limpieza de URLs, menciones, emojis y caracteres especiales.
- Normalización, tokenización, remoción de stopwords y lematización.
- Ejecución de pipelines secuenciales parametrizados (`preprocessing_pipeline`).

Nota de diseño:
---------------
Los modelos de tópicos asumen que los textos ya han sido preprocesados por este
módulo antes de llamar a `fit()` o `transform()`.
"""

