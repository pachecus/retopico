"""Los estados de las tareas, las evaluaciones y los jobs de recolección: el texto
de `status_r`, `status_ev` y `status_s` que devuelve la API.

Es una copia de `backend/lib/dominio/estados.py`, porque el frontend no puede
importar `lib`. Si allá cambia uno, acá también: lo comprueba el test del backend
`tests/unit/test_estados_del_frontend.py`.
"""

READY = "READY"
RUNNING = "RUNNING"
FINISHED = "FINISHED"
INTERRUPTED = "INTERRUPTED"
ERROR = "ERROR"

# En el mismo orden que `ESTADOS_JOB` del backend.
ESTADOS = (READY, RUNNING, FINISHED, INTERRUPTED, ERROR)
