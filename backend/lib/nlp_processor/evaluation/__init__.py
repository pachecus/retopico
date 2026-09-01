"""
Módulo de Evaluación de Tópicos (nlp_processor.evaluation)
==========================================================
Propósito:
----------
Provee métricas cuantitativas y cualitativas para evaluar la calidad,
coherencia y diversidad de los tópicos generados por los modelos.

Responsabilidades previstas:
----------------------------
- Coherencia de tópicos (C_V, UMass, C_NPMI).
- Diversidad de tópicos (Topic Diversity).
- Perplejidad en modelos probabilísticos.

Nota de diseño:
---------------
Este módulo calcula métricas sobre los resultados generados por los modelos y
retorna estructuras de datos simples para que el orquestador persista los
resultados en la tabla `evaluation`.
"""

