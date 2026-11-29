# lib/joblog

[← Volver al índice](../../../README.md#mapa-de-la-documentación)

El log de cada corrida, en JSON Lines, y lo que se calcula a partir de él. Lo
escriben los orquestadores y los ejecutores del cluster; lo lee la API para
servirlo al frontend. Como hay dos lados, **el formato es un contrato**, y por
eso escritura y lectura viven juntas en `jsonl.py`.

Se llama `joblog` y no `logging` para no confundirse con el módulo estándar.

| Archivo | Qué tiene |
|---|---|
| `jsonl.py` | `JobLog`, que escribe; `listar_logs` y `leer_log`, que leen; los nombres de corrida y el reporte de salud. |
| `progress.py` | `summarize_progress`: en qué fase está un run y cuánto le falta, calculado de su log. |

Usa sólo la librería estándar, así que cualquier imagen puede importarlo.

## Dónde quedan los archivos

Un archivo por corrida, en `LOGS_DIR/<area>/<nombre>.jsonl`. `LOGS_DIR` es por
defecto `/app/logs`, que en Docker es el volumen `logs`: los orquestadores lo
montan para escribir y la API en sólo lectura.

| Área | Quién escribe | Nombre del archivo |
|---|---|---|
| [`collection`](../../orchestrators/collection/README.md) | El orquestador de recolección | `schedule_<id>_<fecha>_<hora>`: un job corre todos los días, así que cada corrida lleva su momento. |
| [`processing`](../../orchestrators/processing/README.md) | El orquestador de procesamiento | `run_<id_r>` para una tarea y `evaluation_<id_r>_<id_em>` para una evaluación. |
| [`cluster_preprocessing`](../../orchestrators/cluster/cluster_preprocessing/README.md) | El ejecutor de preprocesamiento del cluster | El nombre del pipeline más un timestamp: ahí no hay `id_r`. |
| [`cluster_modeling`](../../orchestrators/cluster/cluster_modeling/README.md) | El ejecutor de modelos del cluster | El nombre del modelo más un timestamp. |
| `salud` | El orquestador de recolección, al detenerse | Un `.json` por parada, no un log (ver abajo). |

Los nombres de área y de archivo sólo admiten letras, números, guiones y
guiones bajos. Llegan desde la URL de la API, y validarlos contra ese patrón es
lo que impide salirse del directorio.

## El formato de una línea

Cada línea es un objeto JSON:

```json
{"ts": "2026-08-24T03:00:01.250", "level": "INFO", "event": "start", "job": "schedule:1", "service": "youtube"}
```

| Campo | Qué es |
|---|---|
| `ts` | El momento, con milisegundos. |
| `level` | `INFO`, `WARNING` o `ERROR`. |
| `event` | El nombre del evento. Es lo que lee `progress.py`. |
| Contexto | Los campos que se pasaron al crear el `JobLog`. Se repiten en todas las líneas de la corrida. |
| El resto | Lo propio de ese evento. |

Cada línea se escribe también a stdout, así que `docker logs` muestra lo mismo.

El archivo se abre y se cierra en cada línea, a propósito. El caso que más
interesa diagnosticar es el del proceso que muere sin avisar, y ahí un buffer sin
vaciar se pierde entero.

## Cómo se usa

```python
from lib.joblog import JobLog, nombre_corrida_run

log = JobLog("processing", nombre_corrida_run(run.id_r), job=f"run:{run.id_r}")
log.info("start", corrida="Tarea 12")
log.warning("modelo_sin_corpus", detalle="...")
log.info("end", status="FINISHED", secs=log.segundos)
```

Un `JobLog` es de **una** corrida y no se reutiliza. `log.segundos` es lo que
lleva desde que se creó.

## El progreso

`summarize_progress(lines)` toma las líneas ya parseadas de un run y devuelve en
qué fase está, cuánto lleva y, cuando se puede, cuánto le falta. Es una función
pura, sin base ni archivos, para poder probarla contra logs guardados.

Lo único que sabe del orquestador y de los modelos son los nombres de sus
eventos. Si un modelo suma un evento nuevo, alcanza con agregarlo a las tablas
de `progress.py`.

Sólo estima el tiempo restante de las fases que loguean «hecho de total», como
el preprocesamiento o las épocas del ETM. Las que son una caja negra, como el
muestreo de Gibbs de BTM, muestran la fase y cuánto lleva, sin inventar un
restante.

## El reporte de salud

No es un log de corrida: es un JSON por cada parada del orquestador de recolección,
con una foto del estado de la base. Vive en este módulo porque comparte el
volumen y la misma asimetría: el orquestador escribe, la API lee.

`escribir_diagnostico` deja uno nuevo cada vez, sin pisar los anteriores: el
valor está en compararlos. `ultimo_diagnostico` devuelve el más reciente.
