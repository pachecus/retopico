"""Los estados de `schedule`, `run` y `evaluation`.

Son el texto que guarda la base y el que devuelve la API: los valores no se
cambian sin una migración.
"""

READY = "READY"
RUNNING = "RUNNING"
FINISHED = "FINISHED"
INTERRUPTED = "INTERRUPTED"
ERROR = "ERROR"

# El orden importa: MariaDB guarda el ENUM como índice, así que un ORDER BY usa
# este orden. ERROR es terminal; FINISHED e INTERRUPTED vuelven solos a READY.
ESTADOS_JOB = (READY, RUNNING, FINISHED, INTERRUPTED, ERROR)
