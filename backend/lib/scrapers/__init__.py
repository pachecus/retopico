"""Scrapers por red social. Pendiente.

Librería, no contenedor: la importa `orchestrators/scraping`. Va acá y no dentro
del orquestador para que el código de scraping sea testeable por su cuenta, sin
levantar el ciclo entero.

Lo que viene acá **se porta, no se reescribe.** `insertScrap_v2.py` (branch
`add-youtube-db`) tiene lógica ganada a los golpes: rotación de API keys,
reintentos de red, y semántica de "esto quedó incompleto" para no marcar como
terminado lo que falló.
"""
