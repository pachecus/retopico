"""
Nombre de corrida para JobLog, cuando no hay `id_r` (no hay tabla `run`
acá — ver README, "Por qué no hay ningún import de lib.db_manager").
"""

from datetime import datetime


def nombre_corrida_standalone(nombre_pipeline: str | None) -> str:
    """Análogo standalone de `nombre_corrida_run`: acá no hay `id_r`, así que
    el nombre sale del nombre del pipeline (si lo trae la config) y un
    timestamp. Se sanitiza porque `JobLog` valida el nombre contra
    `^[A-Za-z0-9_-]+$` (ver lib/joblog/jsonl.py) y `pipeline.name` es texto
    libre en el archivo de configuración.
    """
    base = nombre_pipeline or "standalone"
    base_sanitizada = "".join(c if c.isalnum() or c in "_-" else "_" for c in base)
    return f"{base_sanitizada}_{datetime.now():%Y%m%d_%H%M%S}"
