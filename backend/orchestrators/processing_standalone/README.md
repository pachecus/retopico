# orchestrators/processing_standalone

Ejecutor de preprocesamiento para correr en el cluster contratado para cargas
pesadas, donde **no** se levanta el resto de la infraestructura: no hay
MariaDB, no hay `lib.db_manager`, no hay API ni frontend. Es un job de una
sola pasada (CSV in, CSV out), no un daemon: arranca, procesa, termina.

`orchestrators/processing/main.py` sigue siendo el camino para corridas
contra la base — este ejecutor es paralelo, no lo reemplaza. Comparte con él
`lib.preprocessing.apply()` (sin tocar) y `lib.joblog.JobLog` (reusado tal
cual); lo único que cambia es de dónde sale el pipeline (archivo en vez de
catálogo) y los mensajes (CSV en vez de la tabla `message`).

## Flujo de trabajo en el cluster

Asumiendo que el setup inicial (más abajo) ya se hizo una vez y `.venv/` ya
existe, el ciclo normal de una corrida es: subir el CSV de entrada, mandar
el batch, esperar, bajar el CSV de salida.

Todos los pasos de transferencia de archivos (subir input, bajar output,
traer el repo) se hacen por el puerto `10022`.

### 1) Mandar un batch a ejecutar

Desde el nodo de **login** (no hace falta pedir sesión interactiva para
esto — el `.sbatch` ya se encarga de correr todo, incluido `singularity
exec`, dentro del job):

```bash
sbatch preprocesamiento1.sbatch
```

El `.sbatch` exporta `SINGULARITY_IMAGE` apuntando a la imagen ya
descargada (`proyect/python311.sif`) — revisá esa línea si movés el archivo
`.sif` de lugar. `run.sh` va a encontrar el venv ya armado en `.venv/` y
correr `main.py` a través de `singularity exec`, sin instalar nada de
nuevo.

Un ejemplo de `sbatch` con lo que vamos a mandar las tareas es:

```bash
#!/bin/bash
#SBATCH --job-name=preproc
#SBATCH --array=28-30
#SBATCH --ntasks=1
#SBATCH --mem=2048
#SBATCH --time=21:30:00
#SBATCH --tmp=4G
#SBATCH --partition=normal
#SBATCH --qos=normal
# Los correos de SLURM sólo traen el asunto; los de inicio/fin con detalle los
# manda run.sh (ver NOTIFICAR_A más abajo). De SLURM alcanza con los casos en
# que run.sh no llega a avisar: si el job falla antes de arrancar, o si se
# está por quedar sin tiempo (TIME_LIMIT_90 = al 90% de --time).
#SBATCH --mail-type=FAIL,TIME_LIMIT_90
#SBATCH --mail-user=cristhian.rossi@fing.edu.uy
#SBATCH --output=slurm-%A_%a.out

# Ejecuta run_28_config.yaml, run_29_config.yaml y run_30_config.yaml, cada
# uno en una tarea del array, contra el mismo CSV de entrada. SLURM reemplaza
# %a por 28, 29 y 30 en tres ejecuciones independientes.

set -euo pipefail
source /etc/profile.d/modules.sh

# Ajustá esta ruta a donde está tu clon del repo dentro del cluster.
PROYECTO_DIR="${HOME}/proyect"
RUN_SH="${PROYECTO_DIR}/uy-social-topic-modeling/backend/orchestrators/processing_standalone/run.sh"

ID_R="${SLURM_ARRAY_TASK_ID}"

INPUT_CSV="${PROYECTO_DIR}/input/input_mensajes.csv"
CONFIG_FILE="${PROYECTO_DIR}/input/run_${ID_R}_config.yaml"
OUTPUT_CSV="${PROYECTO_DIR}/output/procesado_run_${ID_R}.csv"

# Misma imagen que usaste en "run.sh --setup"
SINGULARITY_IMAGE="${PROYECTO_DIR}/python311.sif"

LOGS_DIR="${PROYECTO_DIR}/logs"

# Correo de inicio (datos del job + config) y de fin (resumen + datos del job
# + config). Dejarlo vacío para no recibirlos.
NOTIFICAR_A="cristhian.rossi@fing.edu.uy"
# Tamaño máximo (MB, ya comprimido) del CSV de salida adjunto al correo de fin.
ADJUNTO_MAX_MB=10

# 1 para continuar una corrida que se cortó (ver "Reanudar una corrida").
REANUDAR=0

export INPUT_CSV CONFIG_FILE OUTPUT_CSV SINGULARITY_IMAGE LOGS_DIR NOTIFICAR_A ADJUNTO_MAX_MB REANUDAR

"${RUN_SH}"
```

### Correos de inicio y fin

Con `NOTIFICAR_A` seteada, `run.sh` manda dos correos con `sendmail` (o con
`mail`, sin adjuntos, si el nodo no tiene `sendmail`):

- **Inicio** — asunto `[preproc] inicio: <pipeline> (job <id>_<tarea>)`.
  Trae los datos del job de SLURM (id, tarea del array, nodo, partición,
  CPUs, memoria pedida, tiempo límite), las rutas de entrada/salida y el
  YAML de la configuración completo.
- **Fin** — asunto `[preproc] OK: ...` o `[preproc] ERROR <código>: ...`.
  Trae el resultado con la explicación del código de salida, el resumen de
  la corrida (filas procesadas y retomadas, fallidas, velocidad, duración,
  memoria máxima de Python, ruta del log detallado), la salida de `sacct`
  para el job, los datos de SLURM y el YAML de la configuración. Adjunta:
  - **El log de SLURM** (el archivo de `#SBATCH --output`), siempre, termine
    bien o mal. Si pesa más de 2 MB, sólo sus últimas 2000 líneas (donde
    está el error).
  - **El CSV de salida comprimido** (`.csv.gz`), sólo si la corrida terminó
    OK y el `.gz` pesa hasta `ADJUNTO_MAX_MB` (default 10; `0` para no
    adjuntarlo nunca). Si pesa más, el correo trae la ruta para bajarlo
    por el puerto 10022.

  La sección "Adjuntos" del cuerpo dice qué vino y, si algo no se adjuntó,
  por qué.

Si SLURM corta el job (tiempo límite o `scancel`), `run.sh` atrapa el
`SIGTERM`, espera a que termine Python y manda el correo de fin con código
143 antes de que SLURM lo mate del todo. Todo esto es best effort: si el nodo
no puede mandar correo, queda un aviso en el log de SLURM y la corrida sigue.

> **Por qué `sendmail` y no `mail`:** el `mail` del cluster (heirloom mailx
> 12.5) le pasa el mensaje a `sendmail` y vuelve sin esperar la entrega. Con
> el correo de fin, el job terminaba en ese mismo segundo, SLURM mataba los
> procesos que le quedaban y el correo nunca salía, aunque el log dijera
> "correo enviado". `sendmail` recién vuelve con el mensaje ya en la cola.

> **A confirmar en el cluster:** que los nodos de cómputo tengan `mail` o
> `sendmail` y puedan mandar correo hacia afuera. Se puede probar desde el
> interactivo con `echo prueba | mail -s prueba tu@correo`. El texto de los
> correos queda además en `LOGS_DIR/correo_inicio_<job>.txt` y
> `correo_fin_<job>.txt`, por si no llegan.

### Reanudar una corrida

Mientras corre, la salida se escribe en `<salida>.parcial`, y después de
cada lote se guarda el avance en `<salida>.checkpoint.json`. Recién al
terminar bien, el parcial se renombra a `<salida>`: **si existe `<salida>`,
está completa**.

Si el job se corta (tiempo límite, `scancel`, código 5 por demasiados
fallos), se vuelve a mandar el mismo `sbatch` con `REANUDAR=1` (o
`run.sh ... --reanudar`):

- Descarta lo que se haya escrito después del último checkpoint (un lote a
  medio escribir) y sigue desde la primera fila no confirmada, sin
  duplicados.
- Se niega a reanudar si cambió el CSV de entrada o los pasos del pipeline
  (se compara un hash de los pasos resueltos), para no terminar con una
  salida procesada con dos configuraciones distintas.
- Sin `REANUDAR=1`, si hay un parcial la corrida **no lo pisa**: termina con
  código 1 y pide elegir entre reanudar o borrarlo a mano.

Esto aplica sólo al preprocesamiento: cada mensaje se procesa de forma
independiente, así que cortar y seguir da el mismo resultado que una corrida
entera. No sirve para entrenar modelos de tópicos (LDA, BTM, BERTopic), donde
el resultado depende de ver todo el corpus junto.

### Pendiente: más CPUs por corrida (a consultar con el cluster)

Hoy cada tarea del array procesa su CSV completo en un solo núcleo
(`--ntasks=1`, sin `--cpus-per-task`). Como referencia, un pipeline de
limpieza + jergas + stopwords + lematización con spaCy procesa del orden de
cientos de mensajes por segundo por núcleo, y `normalize_orthography` con
`autocorrect` ~0,7 ms por mensaje. Hay dos formas de repartir el trabajo, a
definir según lo que permita el cluster:

1. **`--cpus-per-task=N` y varios procesos dentro del job.** Un solo job
   pide N núcleos y `main.py` reparte los lotes entre N procesos. Requiere
   cambiar `main.py` (hoy no usa más de un núcleo aunque se le den más:
   `run.sh` sólo le pasa `SLURM_CPUS_PER_TASK` a torch/spaCy como cantidad de
   hilos) y cuidar la memoria: cada proceso carga su propia copia de los
   modelos (spaCy ~100 MB, un LLM varios GB).
2. **Partir el CSV entre tareas del array.** Cada tarea procesa una porción
   (por ejemplo, `--particion 3/10`: las filas cuyo número de fila módulo 10
   da 3) y escribe su propia salida; al final se concatenan. No comparte
   memoria entre tareas y aprovecha el `--array` que ya se usa, pero hoy el
   array se usa para correr distintas configuraciones: habría que combinar
   las dos cosas (por ejemplo, `--array=0-29` = 3 configuraciones × 10
   particiones).

Preguntas para el cluster: cuántos núcleos por tarea se pueden pedir en la
partición `normal`, cuántas tareas de un array corren en simultáneo y si hay
un máximo de jobs en cola por usuario.

### 2) Sacar los outputs del cluster

Una vez que el job terminó (revisá el log en `proyect/logs/` o el estado
del job con las herramientas de slurm del cluster), el CSV de salida queda
en la ruta que le pasaste como `--output` / `OUTPUT_CSV` (típicamente
`proyect/output/`). Para bajarlo a tu máquina, es el mismo `scp` que se usa
para subir archivos, pero con origen y destino invertidos:

```bash
scp -P 10022 usuario@cluster.uy:[ruta del CSV de salida en el cluster] [carpeta destino local]
```

Del mismo modo, para subir el CSV de entrada o un pipeline nuevo antes de
correr el batch:

```bash
scp -P 10022 [archivo origen local] usuario@cluster.uy:[carpeta destino en el cluster]
```

---

## Setup inicial del cluster

Esto se hace **una sola vez** (o cada vez que cambien las dependencias en
`requirements.txt`, o quieras otra versión de Python). Después de esto,
podés mandar el `sbatch` las veces que quieras sin volver a tocar el venv.

### Por qué Singularity y no `virtualenv-3` a secas

El proyecto necesita **Python 3.10+** (usa f-strings, `list[...]`/`dict`
como genéricos, `str | None` en anotaciones). Este cluster no tiene ningún
módulo de Python más nuevo que el del sistema (`module avail` no muestra
nada de Python), y el que arma `virtualenv-3` es **3.4.9** — no alcanza, ni
para instalar dependencias (`pyspellchecker` no tiene versión compatible con
3.4) ni para correr `main.py` (falla con `SyntaxError` apenas arranca).

La alternativa que dan las reglas del cluster cuando no hay una versión
instalable directamente es Singularity: correr todo — venv, pip, `main.py`
— adentro de un contenedor con un Python moderno.

### Estructura de carpetas esperada

El lugar de desarrollo en el cluster debería tener estas carpetas:

```
slurm-*
sbatch*
proyect/
 -input/
 -logs/
 -output/
 -uy-social-topic-modeling/
 -python311.sif
```

### Pasos

**1) Pedir el trabajo interactivo**

```bash
interactivo -gn
```

Esto da una sesión interactiva por 30 minutos en la partición `normal`.
Hay que esperar a que asigne el nodo (el prompt cambia al hostname del nodo
de cómputo, no el del login).

**2) Bajar la imagen de Python (una sola vez)**

```bash
singularity pull "${HOME}/proyect/python311.sif" docker://python:3.11-slim
```

Es la imagen oficial de Python (Docker Hub), liviana. Esto solo descarga —
si el nodo de cómputo no tiene salida a internet, probar este paso desde el
login en cambio (el resto de los pasos sí tienen que ser en el interactivo).
Si da un error de red, avisar para revisar si hace falta un proxy.

**3) Ir a la carpeta del ejecutor**

> [!WARNING]  
> Si no tenes el proyecto descargado aca te enseño como hacerlo
> ```
> git clone https://github.com/pachecus/uy-social-topic-modeling.git
> # Cuando pida password, pegar el PAT (no la contrasena de GitHub)
> ```

```bash
cd "${HOME}/proyect/uy-social-topic-modeling/backend/orchestrators/processing_standalone"
```

(Ajustar la ruta si el clon del repo está en otro lado — es la misma
`PROYECTO_DIR` que usa el `.sbatch`. El repo en sí se trae/actualiza también
por `scp`/git sobre el puerto `10022`.)

**4) Correr el setup, apuntando a la imagen**

```bash
SINGULARITY_IMAGE="${HOME}/proyect/python311.sif" ./run.sh --setup
```

Esto crea el virtualenv en `.venv/` usando el Python **de adentro de la
imagen** (3.11), y ahí instala las dependencias de
`lib/preprocessing/requirements.txt` más las propias del ejecutor. Al final
loguea la versión de Python del venv — confirmar que diga 3.11.x, no 3.4.x.

Además descarga, aprovechando que el interactivo tiene internet, lo que los
pasos necesitan en tiempo de ejecución, para que los jobs batch no dependan
de la red:

- el modelo de spaCy `es_core_news_sm` (para `lemmatize` con `spacy`);
- el diccionario de español de `autocorrect` (para `normalize_orthography`
  con `autocorrect`; queda guardado dentro del venv).

Si una de estas descargas falla, el setup termina igual con un aviso que
dice cuál: sólo la necesitan los pipelines que usan ese paso, y se puede
reintentar corriendo el setup de nuevo (no reinstala lo que ya está).

**4b) (Opcional) Pasos pesados: LLMs y stanza**

```bash
SINGULARITY_IMAGE="${HOME}/proyect/python311.sif" ./run.sh --setup --con-llm \
    --modelos-hf "Qwen/Qwen2.5-1.5B-Instruct BSC-LT/salamandra-2b-instruct"
```

`--con-llm` instala `lib/preprocessing/requirements-llm.txt` (torch de sólo
CPU, transformers, stanza, google-genai; varios GB) y baja el modelo de
stanza para español. `--modelos-hf` baja de antemano los modelos de
HuggingFace que vayan a usar `llm_process`/`gemma_local`. Todo queda en
`.cache/` dentro de esta carpeta. Para Gemma hay que exportar antes
`HF_TOKEN` en la sesión (ver `.env.example` en la raíz del repo).

Las corridas trabajan sin red (`HF_HUB_OFFLINE=1`): si un pipeline usa un
modelo que no se bajó en el setup, la prueba de arranque corta la corrida
con código 4 en vez de intentar descargarlo a mitad del job. Ojo con la
memoria: un modelo de 1,5B–2B parámetros en CPU ocupa ~6–8 GB de RAM, muy
por encima del `--mem=2048` del ejemplo.

Si en algún momento se prefiere no usar Singularity (por ejemplo si el
cluster suma un módulo de Python 3.10+ más adelante), correr
`./run.sh --setup` sin la variable `SINGULARITY_IMAGE`: ahí vuelve a usar
`virtualenv-3` con el Python del sistema.

**5) Salir del interactivo (opcional)**

```bash
exit
```

**6) Mandar el job real**

Ver la sección "Mandar un batch a ejecutar" más arriba — desde acá en
adelante ya no hace falta repetir el setup.

Si en algún momento se borra `.venv/`, se cambia de imagen, o cambian las
dependencias, se repiten los pasos 1, 3 y 4 (el 2 solo si se cambia de
imagen).

---

## Qué hace `run.sh`

Con `--setup` (sólo en un trabajo interactivo): crea el virtualenv en
`.venv/`, instala `lib/preprocessing/requirements.txt` más
`requirements.txt` de esta carpeta (`PyYAML`) y descarga los datos y modelos
(ver "Setup inicial del cluster"). Con `--con-llm`, además
`requirements-llm.txt`. No instala nada de `lib/db_manager` ni de scraping.

En una corrida:

1. Valida que el CSV de entrada, el archivo de configuración y el venv
   existan.
2. Configura el entorno: `HF_HOME`/`STANZA_RESOURCES_DIR` apuntando a
   `.cache/`, `HF_HUB_OFFLINE=1`, y `OMP_NUM_THREADS` igual a los CPUs que
   asignó SLURM (si no, torch/spaCy abren tantos hilos como núcleos tenga el
   nodo y compiten con otros jobs).
3. Manda el correo de inicio (si `NOTIFICAR_A` está seteada).
4. Invoca `main.py` con `PYTHONPATH` apuntando a `backend/`, para que
   `import lib.preprocessing` y `import lib.joblog` resuelvan igual que
   dentro del contenedor del orquestador real (que corre con `backend/`
   copiado como cwd). `main.py` corre primero una **prueba de arranque**:
   aplica el pipeline a un texto de ejemplo antes de abrir el CSV, así un
   modelo o una librería que falta corta la corrida en segundos (código 4)
   en vez de hacer fallar cada uno de los millones de mensajes.
5. Manda el correo de fin, con el resumen que deja `main.py` en
   `LOGS_DIR/resumen_<job>.txt`.
6. Propaga el exit code de `main.py`. Si falla, `run.sh` falla visible con
   ese mismo código — no se traga el error.

## Módulos

La lógica está separada en tres módulos, además de `main.py` (entrypoint:
argparse, wiring, exit codes). No es un paquete Python (no hay
`__init__.py`): `run.sh` invoca `main.py` directo como script, así que estos
tres se importan por nombre a secas (`import config`, no `from . import
config`) — Python agrega el directorio del script a `sys.path`
automáticamente al correrlo así. Cada uno es testeable por separado, sin
tocar los otros:

- **`config.py`** — parsea el archivo de configuración YAML y resuelve
  `pipeline.steps` a la lista de `(modulo, params)` que espera `apply()`
  (`cargar_config`); el aviso de `autocorrect` (`advertir_si_autocorrect`); y
  la lectura opcional del bloque `run:` (`metadata_run`, ver más abajo).
- **`csv_io.py`** — el contrato de columnas del CSV de entrada
  (`COLUMNAS_ENTRADA_REQUERIDAS`) y el loop de lectura/escritura por lotes
  (`procesar_csv`).
- **`nombres.py`** — el nombre de corrida para `JobLog`
  (`nombre_corrida_standalone`), a partir del nombre del pipeline y un
  timestamp (acá no hay `id_r`).

## Formato del archivo de configuración

YAML. Se eligió YAML y no JSON por dos motivos concretos, no por preferencia
estética: permite comentarios (documentar en el propio archivo por qué una
corrida de cluster usa tal lista de stopwords o tal librería de ortografía,
en vez de esa razón viviendo solo en un commit message) y es más legible que
el JSON equivalente para una lista anidada como `pipeline.steps`. El costo es
una dependencia extra (`PyYAML`), aceptable frente a la ganancia de
legibilidad para un archivo que un humano va a escribir y revisar a mano
antes de encolar un backfill. Solo se soporta YAML, no los dos formatos: dos
formatos conviviendo es una fuente de inconsistencia que no aporta nada acá.

Estructura, equivalente standalone de `preprocessing` + `pipeline_sequence` +
`params_p` (ver `lib/preprocessing/README.md`):

```yaml
pipeline:
  name: cluster-backfill-2026-09
  steps:
    - modulo: clean_noise
      quitar_urls: true
      quitar_menciones: true
      emoji_accion: borrar
      quitar_puntuacion: true
    - modulo: delete_stopwords
      archivo: spanish.txt
    - modulo: normalize_orthography
      libreria: spellchecker
      idioma: es
    - modulo: dictionary_filter
```

- `pipeline.name` es libre (aparece en los logs y en el nombre del archivo de
  log de esta corrida); no tiene que ser único ni matchear nada del catálogo
  de base de datos.
- `pipeline.steps` es una lista **ordenada**: se aplica en ese orden, igual
  que `order_ps` en `pipeline_sequence`.
- Cada paso es un mapa con `modulo` (obligatorio, clave de
  `lib/preprocessing/steps/__init__.py`) y sus parámetros propios al mismo
  nivel — exactamente la misma forma que hoy tiene `params_p` en la base (ver
  tabla de parámetros por paso en `lib/preprocessing/README.md`).

### `from_file_steps`

`lib/preprocessing/pipeline.py` suma `from_file_steps(config: dict) ->
list[tuple[str, dict]]`, al lado de `from_db_steps`, sin reemplazarla — el
orquestador real sigue usando `from_db_steps`. Recibe el dict ya parseado
(no el path del archivo: leer y parsear el YAML es responsabilidad de
`main.py`, no de la librería, por la misma razón que `from_db_steps` recibe
filas ya traídas y no abre la conexión) y devuelve exactamente lo que
`from_db_steps` devuelve, para pasarlo tal cual a `apply()` sin tocar
`pipeline.py` en ningún otro punto.

Valida cada `modulo` contra `steps.available()` **antes** de devolver nada:
si un paso referencia un módulo que no existe en código, o no tiene
`modulo`, o `pipeline.steps` está vacío o mal formado, `from_file_steps` tira
un `ValueError` con el detalle. `main.py` lo atrapa y sale con código de
error 1 antes de abrir el CSV — un error de config aparece al arrancar, no a
mitad de un backfill de millones de mensajes.

### El bloque `run:` (opcional)

El YAML que arma `GET /runs/{id_r}/exportar/yaml` en la API trae además un
bloque `run:` (`id_r`, `desc_r`, `id_pp`, `id_ss`,
`preprocesamiento_ya_aplicado`, `exportado_el`) delante de `pipeline:`. Este
ejecutor lo ignora por completo para decidir cómo procesar — sólo lee
`config.get("pipeline")`, nunca `config.get("run")` — así que un archivo con
o sin ese bloque se comporta exactamente igual acá. `config.metadata_run`
lo lee únicamente para pasarlo como metadata a `JobLog` (trazabilidad: poder
ver en el log standalone a qué `run.id_r` de la base corresponde esta
corrida, sin abrir la base). El bloque es opaco para este ejecutor a
propósito: quien sí lo interpreta es `POST /runs/{id_r}/importar`, del lado
de la API, al volver a escribir el resultado en `message_versions`.

### `normalize_orthography` y salida a internet

Si la config trae `normalize_orthography` con `libreria: autocorrect`,
`main.py` loguea (`JobLog.warning`, evento `aviso_autocorrect`) que ese paso
necesita el diccionario del idioma. `run.sh --setup` lo descarga dentro del
venv; si esa descarga había fallado, la prueba de arranque lo intenta de
nuevo y, sin salida a internet, corta la corrida con código 4 antes de
procesar nada.

## Contrato del CSV

**Entrada** — columnas requeridas, en cualquier orden:

```
id_m,red_social,foro,thread,fecha,mensaje
```

Solo `id_m` y `mensaje` se usan para procesar. El resto de las columnas
(`red_social`, `foro`, `thread`, `fecha`) viaja intacto al output: se decidió
así, y no un CSV de salida solo con `id_m,mensaje_procesado`, para no perder
trazabilidad una vez que el CSV sale de la base — sin esas columnas, un
archivo de salida aislado no dice de qué mensaje salió cada línea sin volver
a cruzar contra la tabla `message`.

**Salida:**

```
id_m,red_social,foro,thread,fecha,mensaje,mensaje_procesado
```

Todas las columnas de entrada, en el mismo orden, más `mensaje_procesado` al
final.

Encoding UTF-8 en ambos extremos, mismo criterio que
`sys.stdout.reconfigure(encoding="utf-8", errors="replace")` en
`orchestrators/processing/main.py`.

Si al CSV de entrada le falta alguna de las columnas requeridas, `main.py`
sale con error antes de procesar nada (código de salida 2).

### Filas malformadas

Si una fila del CSV de entrada trae más campos de los que declara el
encabezado (típicamente una coma sin comillar dentro de `mensaje`), no se
adivina dónde va cada pedazo: se cuenta como fallida, se deja constancia en
el log (evento `fila_malformada`, con el `id_m` y los campos sobrantes) y se
sigue con el resto del lote — no tira abajo la corrida completa por una fila
mal escapada en un CSV de millones de líneas.

## Por qué lotes y no todo en memoria

Mismo criterio que `TAMAÑO_LOTE = 1000` en `orchestrators/processing/main.py`
(acá, `--batch-size`, default `1000`): se lee un lote del CSV con
`csv.DictReader`, se aplica `apply()` a cada mensaje del lote, y se escribe
ese lote al CSV de salida de forma incremental (`writer.writerows` +
`flush()`) antes de leer el siguiente. No se usa `pandas`: la lectura es
secuencial, y `csv.DictReader`/`DictWriter` de la librería estándar alcanzan
sin cargar el archivo entero en memoria — relevante para volúmenes del orden
de los 12,5M de mensajes que menciona `lib/nlp_processor/README.md`. Por eso
`requirements.txt` de esta carpeta solo tiene `PyYAML`.

## Manejo de errores

Un mensaje individual que hace fallar `apply()` (por ejemplo, un paso mal
configurado que sólo se manifiesta con cierto contenido) no tira abajo el
resto del lote ni de la corrida: se loguea (evento `mensaje_fallido`, con
`id_m` y el error) y esa fila sale con `mensaje_procesado` vacío. Los
contadores quedan en cada línea de progreso del log (evento `progreso`, que
además trae `avance_pct`, `mensajes_por_seg` y `restante_min`) y en el evento
final `preprocesamiento_completo`, para poder ver después cuántas filas
necesitan revisión manual.

Dos resguardos evitan que un problema que afecta a **todos** los mensajes
consuma el job entero produciendo columnas vacías:

- **Prueba de arranque:** antes de abrir el CSV, cada paso se aplica a un
  texto de ejemplo. Si falla (falta el modelo de spaCy, un modelo de
  HuggingFace que no se bajó en el setup, `GEMINI_API_KEY`), la corrida
  termina con código 4.
- **Umbral de fallos por lote:** si en un lote de 20 filas o más falla más
  del 50% de los mensajes (configurable con `--max-fallos-lote`; 100 lo
  desactiva), la corrida se corta con código 5 sin escribir ese lote. El
  caso típico es un recurso que deja de responder a mitad de camino (se
  agotó la cuota de una API). Una vez resuelto, se sigue con `--reanudar`.

Los campos del CSV no tienen límite de tamaño: el módulo `csv` corta por
default en 128 KB, y un mensaje más largo tiraba abajo la corrida entera.

Códigos de salida de `main.py` (y por lo tanto de `run.sh`, que los
propaga):

| Código | Motivo |
|---|---|
| `0` | Corrida terminada (puede haber filas fallidas individuales; el proceso en sí no falló). |
| `1` | Archivo de configuración inválido: YAML mal formado, falta `pipeline.steps`, o un paso referencia un `modulo` que no existe en código. También `--batch-size`/`--max-fallos-lote` inválidos, un parcial previo sin `--reanudar`, o un `--reanudar` con otra entrada/configuración. |
| `2` | CSV de entrada inexistente o sin las columnas requeridas. |
| `3` | Error inesperado durante el procesamiento (no clasificado en los demás). |
| `4` | Algún paso falló en la prueba de arranque (modelo, librería o variable de entorno que falta). |
| `5` | Corrida abortada: un lote superó el umbral de mensajes fallidos. Se puede continuar con `--reanudar`. |
| `143` | (lo reporta `run.sh`) SLURM cortó el job por tiempo límite o `scancel`. Se puede continuar con `--reanudar`. |

## Logs

Se reusa `lib.joblog.JobLog` sin adaptarlo: ya está desacoplado de la base
(escribe a `LOGS_DIR/<area>/<nombre>.jsonl` + stdout, ver
`lib/joblog/jsonl.py`). El área es `processing_standalone`; el nombre de la
corrida sale de `pipeline.name` (sanitizado) más un timestamp, ya que acá no
hay `id_r` para usar `nombre_corrida_run`. Mismo formato JSONL que el resto
del proyecto, así que se puede revisar junto a los logs del orquestador real
si hace falta comparar corridas.

## No-objetivos

- No implementa corridas de modelo ni embeddings: `lib/nlp_processor` sigue
  sin existir. Esto es solo la etapa de preprocesamiento de texto.
- No toca la tabla `run`, `crud.py`, ni `orchestrators/processing/main.py`.
- No cambia la firma ni el comportamiento de `apply()`, `from_db_steps()`, ni
  de ningún paso en `lib/preprocessing/steps/*.py`.
- No resuelve el "tapón conocido" de las listas de palabras versionadas
  fuera de la base (ver `lib/nlp_processor/README.md`): el archivo de
  configuración solo referencia el nombre del archivo en `hardware/`, igual
  que hace `params_p` hoy.