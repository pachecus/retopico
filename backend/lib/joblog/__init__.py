"""Log de corridas de los orquestadores. Ver `jsonl.py`.

Es lo único que los dos orquestadores comparten, y no por elegancia: el frontend
lee estos archivos a través de la API, así que el formato es un contrato. Si cada
orquestador inventara el suyo, el frontend necesitaría dos parsers.

Se llama `joblog` y no `logging` para no generar dudas al leer el archivo: acá
adentro `import logging` traería la stdlib, pero nadie quiere tener que
verificarlo.

    from lib.joblog import JobLog, nombre_corrida_run

    log = JobLog("processing", nombre_corrida_run(42), job="run:42")
    log.info("start")
    log.error("fail", error="quota_exhausted")
    log.info("end", status="ERROR", secs=log.segundos)
"""

from .jsonl import (
    JobLog,
    LOGS_DIR,
    leer_log,
    listar_logs,
    nombre_corrida_run,
    nombre_corrida_schedule,
    prefijo_schedule,
)

__all__ = [
    "JobLog",
    "LOGS_DIR",
    "leer_log",
    "listar_logs",
    "nombre_corrida_run",
    "nombre_corrida_schedule",
    "prefijo_schedule",
]
