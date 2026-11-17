# dominio

Las reglas que tienen que entender igual todos los procesos. Son tres módulos chicos:

| Módulo | Qué tiene |
|---|---|
| `estados.py` | Los estados de `schedule`, `run` y `evaluation` (`READY`, `RUNNING`, `FINISHED`, `INTERRUPTED`, `ERROR`) y `ESTADOS_JOB`, la tupla con la que `db_manager` define la columna. |
| `params_run.py` | Las claves de `params_r` (`fecha_inicio`, `fecha_fin`, `idiomas`, `prob_min`, `prob_max`, `foros`, `cluster`, `serie`) y una función para leer cada una. |
| `ejecucion.py` | `deriva_hilos`: si una instancia calcula además los tópicos por hilo. |

## Por qué es un paquete aparte

Solo usa la librería estándar. Lo importan procesos que no tienen SQLAlchemy (el
ejecutor de modelos del cluster, a través de `nlp_processor`) y procesos que no
tienen numpy (los orquestadores, a través de `db_manager`). Adentro de cualquiera
de esas dos librerías, alguno de los dos no podría importarlo.

## Qué no cambia sin más

Los valores de los estados son el texto que guarda la base (un `ENUM`) y el que
devuelve la API: cambiarlos pide una migración. El orden de `ESTADOS_JOB` también
importa, porque MariaDB ordena un `ENUM` por su posición.

Los nombres de las claves de `params_r` están guardados en los runs que ya
existen: cambiar uno deja a esos runs sin su filtro.

El frontend no importa este paquete (corre en otro contenedor, sin `lib/`): tiene
los mismos textos escritos por su cuenta.
