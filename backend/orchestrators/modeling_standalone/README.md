# orchestrators/modeling_standalone

[← Volver al índice](../../../README.md#mapa-de-la-documentación)

Ejecutor de modelos de tópicos para el cluster, donde no hay base, API ni
frontend. Es un job de una sola pasada: lee un CSV de textos ya preprocesados y un
YAML con el modelo, corre el modelo y deja una **carpeta de resultado** que después
se importa en la base.

Es el hermano de [`processing_standalone`](../processing_standalone/README.md) (misma disciplina: CSV y YAML, `JobLog`,
exit codes, validación al arrancar, Singularity) y el análogo sin base de
`_ejecutar_modelo` en [`orchestrators/processing`](../processing/README.md). Los dos llaman a la misma función,
`ejecutar_modelo` de [`lib/nlp_processor`](../../lib/nlp_processor/README.md), así que **un modelo da lo mismo por
cualquiera de los dos caminos**: el orquestador local para pruebas chicas, el
cluster para lo pesado.

## El flujo completo en el cluster

```
CSV de mensajes ──► processing_standalone ──► CSV con mensaje_procesado
                                                    │
                          YAML del modelo ──► modeling_standalone ──► carpeta de resultado ──► importar en la base
```

Son dos jobs encadenados: el preprocesamiento no sabe nada de modelos y este
ejecutor no preprocesa. Si el texto ya está preprocesado (exportado de la base), se
salta el primero.

Para una **tarea del sistema** ese encadenado ya está armado: `../cluster/lanzar.sh`
decide qué jobs hacen falta, los lanza con la dependencia y, en una inferencia,
busca el modelo entrenado. La tarjeta de la tarea da los comandos. Ver el
[README de cluster](../cluster/README.md). "Mandar una corrida", más abajo, es para
correr este ejecutor a mano.

## Entrada

**CSV**: `id_m` (más `id_t` cuando el modelo opera con `unidad: hilo`, como LDA por
defecto) y una columna de texto, por defecto `mensaje_procesado` (la que agrega
`processing_standalone` o exporta `/runs/{id_r}/exportar/textos`); se cambia con
`--columna-texto`. El resto de las columnas se ignora.

- Con `unidad: mensaje`: cada fila no vacía es un documento identificado por `id_m`.
- Con `unidad: hilo`: `ejecutar_modelo` agrupa internamente las filas no vacías por
  `id_t` (ordenadas por `id_m` ascendente y concatenadas con un espacio) y luego
  expande las asignaciones de cada hilo a sus mensajes (`id_m`).
- Las filas con texto vacío se omiten y se cuentan (`omitidos_vacios`): un mensaje
  que no sobrevivió al preprocesamiento no aporta nada, igual que en
  `crud.mensajes_limpios_para_run`.
- Las filas malformadas (más campos que el encabezado, `id_m` o `id_t` que no es un
  entero) se omiten, se cuentan y quedan en el log.
- Un `id_m` repetido es un error (código 2): los embeddings se alinean por id.
- Se lee entero en memoria: el modelo necesita el corpus completo.

**YAML**:

```yaml
run:                 # opcional: trazabilidad, se copia al log y al manifiesto
  id_r: 12
modelo:
  nombre: BERTopic   # name_mdl del catálogo (tiene que estar en lib/nlp_processor/models/registro.py)
  id_mi: 3           # opcional, trazabilidad
  entrenar: true     # false: asignar con un modelo ya entrenado (--modelo-entrenado)
  params:            # los params_mi de la instancia, tal cual
    embeddings: sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2
    min_cluster_size: 15
    stopwords_archivo: spanish.txt
```

`params` se interpreta igual que en el orquestador local (ver `separar_config`):
`unidad`, `derivar_hilos` y `embeddings` son de ejecución y el resto va al
constructor del modelo. **Todo se valida antes de leer el CSV**, incluido construir
el modelo una vez: un parámetro mal escrito sale con código 1 al arrancar, no
después de horas de embeddings.

## Salida

```
<--salida>/
    manifest.json     se escribe último: qué se corrió, sobre qué, host, versiones, tiempos
    topics.json       tópicos con índice, nombre, palabras con peso y marca de outlier
    assignments.csv   id_m,topic_idx,score — un mensaje por fila
    modelo.pkl        el modelo entrenado (BTM, BDP, LDA, GSDMM, LLM); BERTopic y el ETM dejan un directorio modelo/
    embeddings/       si el modelo los usa y no se pasó --embeddings
```

El formato lo definen `escribir_salida` y `leer_salida`
([`lib/resultado_modelo/__init__.py`](../../lib/resultado_modelo/__init__.py)): el importador
lee con la misma función con la que se escribe. **Una carpeta sin `manifest.json`
es una corrida que no terminó** y no se importa.

Una carpeta con un resultado completo no se pisa (código 1) salvo con
`--sobrescribir`. En ese caso el manifiesto viejo se borra al empezar, para que si
la corrida nueva falla la carpeta no siga pareciendo completa.

## Retomar

Los embeddings son la parte larga y **se retoman**: si el job se corta (un nodo
`besteffort` puede ser desalojado), relanzarlo con la misma `--salida` y los mismos
`--embeddings` sigue desde el último chunk escrito. Si ya están completos, se
reutilizan. Lo que no se retoma es el entrenamiento (UMAP, HDBSCAN, Gibbs): conviene
correrlo en la partición `normal`, que no desaloja.

Con `--embeddings-compartidos`, la carpeta de `--embeddings` es común a varias
corridas: cada cálculo va a un subdirectorio con el nombre del modelo de embeddings y
una huella de los textos, y otra corrida que embebe lo mismo (otra combinación de la
misma grilla) lo reutiliza en vez de calcularlo. Es lo que usa
`../cluster/modelo.sbatch`, con `~/proyect/embeddings`. Dos corridas que comparten un
cálculo no se lanzan a la vez: escribirían el mismo directorio (ver el README de
`cluster`, "Una grilla entera").

## Setup en el cluster (una vez)

Dentro de un **trabajo interactivo** (el setup tarda más que los 30 minutos de
`interactivo -gn`):

```bash
srun --time=01:30:00 --partition=normal --qos=normal --cpus-per-task=4 --mem=16384 --pty bash -l
```

**1. Wheel de bitermplus.** No tiene wheel para Python 3.11 y la imagen slim no
trae compilador ni la librería de OpenMP. Se compila una vez en la imagen completa
y se le incorpora esa librería:

```bash
FULL=~/proyect/python311full.sif
[[ -f $FULL ]] || singularity pull $FULL docker://python:3.11
mkdir -p ~/proyect/wheels
singularity exec $FULL python3 -m pip wheel bitermplus==0.6.12 --no-deps -w ~/proyect/wheels
singularity exec $FULL python3 -m venv ~/proyect/venv_build
singularity exec $FULL ~/proyect/venv_build/bin/python3 -m pip install auditwheel patchelf
singularity exec $FULL sh -c 'export PATH=$HOME/proyect/venv_build/bin:$PATH; auditwheel repair ~/proyect/wheels/bitermplus-0.6.12-*.whl -w ~/proyect/wheels/repaired'
```

Hay que repetirlo si cambia la versión de `bitermplus` o la de Python.

**2. El venv:**

```bash
cd ~/proyect/uy-social-topic-modeling/backend/orchestrators/modeling_standalone
SINGULARITY_IMAGE=~/proyect/python311.sif WHEELHOUSE=~/proyect/wheels/repaired bash run.sh --setup
```

Termina importando todo; si algo falla, el mensaje de `pip` dice qué. Un venv armado
antes de que el ETM tuviera skip-gram no tiene gensim: volver a correr `--setup`, que
instala lo que falte sin rehacer lo demás.

**3. Bajar el modelo de embeddings una vez**, para que las corridas no dependan de
la red y no lo bajen todas a la vez:

```bash
export HF_HOME=~/proyect/hf_cache
singularity exec ~/proyect/python311.sif .venv/bin/python3 -c \
  "from sentence_transformers import SentenceTransformer; SentenceTransformer('sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2')"
```

Con el modelo LLM, lo mismo para cada modelo de HuggingFace que use una instancia
(si es gated, como Gemma o Llama, antes `export HF_TOKEN=<tu token>`).
`cluster/lanzar.sh` avisa con este comando si falta:

```bash
export HF_HOME=~/proyect/hf_cache
singularity exec ~/proyect/python311.sif .venv/bin/python3 -c \
  "from huggingface_hub import snapshot_download; snapshot_download('Qwen/Qwen2.5-1.5B-Instruct')"
```

## Mandar una corrida

Una tarea del sistema se lanza con `../cluster/lanzar.sh`, que usa
`../cluster/modelo.sbatch`. A mano (un CSV propio, otros recursos), un `.sbatch`
como este, con los mismos nombres de archivo que usa ese flujo:

```bash
#!/bin/bash
#SBATCH --job-name=bertopic
#SBATCH --ntasks=1
#SBATCH --cpus-per-task=8
#SBATCH --mem=32768
#SBATCH --time=12:00:00
#SBATCH --tmp=20G
#SBATCH --partition=normal
#SBATCH --qos=normal
#SBATCH --output=%x-%j.out
set -euo pipefail
source /etc/profile.d/modules.sh

PROYECTO="${HOME}/proyect"
export SINGULARITY_IMAGE="${PROYECTO}/python311.sif"
export HF_HOME="${PROYECTO}/hf_cache" HF_HUB_OFFLINE=1
export LOGS_DIR="${PROYECTO}/logs"

# Embeddings en /scratch (disco local rápido); el resultado, chico, en el HOME.
# Ojo: /scratch es de cada nodo. Para retomar un job cortado en otro nodo, los
# embeddings a medias no están: se recalculan (o usar una carpeta del HOME).
bash "${PROYECTO}/uy-social-topic-modeling/backend/orchestrators/modeling_standalone/run.sh" \
    --input "${PROYECTO}/output/run_12_procesado.csv" \
    --config "${PROYECTO}/input/run_12_config.yaml" \
    --salida "${PROYECTO}/output/run_12_modelo" \
    --embeddings "/scratch/${USER}/emb_run_12"
```

- `--hilos` sale de `SLURM_CPUS_PER_TASK` si no se pasa, y `run.sh` alinea también
  los hilos de UMAP (numba) y de las librerías numéricas.
- La memoria: con MiniLM (384 dimensiones), 1 millón de mensajes son ~1,5 GB de
  embeddings; lo que más pide es UMAP, que **no está medido a escala todavía**.
  Mirar el `MaxRSS` de `sacct` en las primeras corridas y ajustar.
- El log registra el nodo y los mensajes por segundo de los embeddings. En pruebas,
  el mismo cálculo dio ~300 por segundo en un nodo y ~42 en otro (`node25`), sin
  explicación todavía: si la primera línea de progreso es baja, conviene saberlo
  temprano.

## Variables de entorno (`.env`)

Los modelos que lo necesitan (hoy el LLM con `proveedor: gemini`, con
`GEMINI_API_KEY` y, si hay más keys, `GEMINI_API_KEYS`) leen la clave del entorno. En Docker la inyecta compose, pero
en el cluster nadie lee el `.env`
por sí solo, así que `run.sh` carga el de la raíz del repo antes de lanzar Python
(`cargar_env`, en `../cluster/entorno.sh`; Singularity hereda el entorno):

- Alcanza con copiar el `.env` a la raíz del repo en el cluster
  (`~/proyect/uy-social-topic-modeling/.env`). Otra ruta: `ENV_FILE=...`.
- Se lee línea por línea, sin `source`: los valores pueden ir entre comillas y
  traer espacios o `$`, y los finales de línea de Windows (CRLF) no molestan.
- Una variable ya exportada en el entorno tiene prioridad sobre la del `.env`.
- Sin `.env`, la corrida sigue con un aviso en el log: solo falla si el modelo
  necesita una variable que falta.
- El log lista los nombres cargados, nunca los valores.

## Correos

Con `NOTIFICAR_A` seteada, `run.sh` avisa al arrancar y al terminar, con el mismo
mecanismo que `processing_standalone` (`../cluster/correo.sh`: `sendmail`, o
`mail` sin adjuntos; best effort, un correo que no sale no frena la corrida):

- **Inicio**, `[modelo] inicio: <modelo>, instancia <nombre> (<entrenamiento o inferencia>)`:
  los datos del job de SLURM, los archivos y el YAML.
- **Fin**, `[modelo] OK: ...` o `[modelo] ERROR <código>: ...`: el código de
  salida explicado, cuántos tópicos y documentos salieron (y cuántos sin tópico),
  el tiempo, las palabras de cada tópico, `sacct`, los datos de SLURM y el YAML.
  Adjunta el log de SLURM y, si terminó bien, el resultado comprimido con el
  nombre de la carpeta de salida (`run_<ID>_modelo.zip` en el flujo del
  cluster), el mismo `.zip` que se importa. Solo si pesa hasta
  `ADJUNTO_MAX_MB` (default 10; `0` para no adjuntarlo nunca).

Si SLURM corta el job (tiempo límite, `scancel`), el correo de fin sale con
código 143.

## Códigos de salida

| Código | Motivo |
|---|---|
| `0` | Resultado completo en `--salida`. |
| `1` | Configuración inválida: YAML, modelo no registrado, parámetros, falta `--modelo-entrenado`, `--hilos` inválido, o la salida ya tiene un resultado y no se pidió `--sobrescribir`. |
| `2` | CSV inexistente, sin las columnas, con `id_m` repetidos o sin ningún texto. |
| `3` | Error durante la corrida. |

## Módulos

`main.py` (entrypoint), `config.py` (el YAML) y `csv_io.py` (el CSV). No es un
paquete: `run.sh` invoca `main.py` como script y los otros dos se importan por
nombre.
