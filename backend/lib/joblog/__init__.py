"""Log de corridas de los orquestadores. Ver `jsonl.py` y el README de cada uno.

Es lo único que los dos orquestadores comparten: el frontend lee estos archivos
vía API, así que el formato es un contrato. Se llama `joblog` y no `logging` para
no generar dudas al leer el archivo.
"""

from .jsonl import (
    JobLog,
    escribir_diagnostico,
    id_de_schedule,
    leer_log,
    listar_logs,
    nombre_corrida_run,
    nombre_corrida_schedule,
    prefijo_schedule,
    ultimo_diagnostico,
)
from .progress import summarize_progress

__all__ = [
    "JobLog",
    "escribir_diagnostico",
    "id_de_schedule",
    "leer_log",
    "listar_logs",
    "nombre_corrida_run",
    "nombre_corrida_schedule",
    "prefijo_schedule",
    "summarize_progress",
    "ultimo_diagnostico",
]
