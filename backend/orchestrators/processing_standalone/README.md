# orchestrators/processing_standalone

Ejecutor de preprocesamiento para correr en el cluster contratado para cargas
pesadas, donde **no** se levanta el resto de la infraestructura: no hay
Postgres, no hay `lib.db_manager`, no hay API ni frontend. Es un job de una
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
#SBATCH --mail-type=ALL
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

export INPUT_CSV CONFIG_FILE OUTPUT_CSV SINGULARITY_IMAGE LOGS_DIR

"${RUN_SH}"
```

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

1. Valida que el CSV de entrada y el archivo de configuración existan.
2. Crea (si no existe) un virtualenv en `.venv/` dentro de esta carpeta e
   instala **únicamente** `lib/preprocessing/requirements.txt`
   (`pyspellchecker`, `autocorrect`) más `requirements.txt` de esta carpeta
   (`PyYAML`). No instala nada de `lib/db_manager` ni de scraping.
3. Invoca `main.py` con `PYTHONPATH` apuntando a `backend/`, para que
   `import lib.preprocessing` y `import lib.joblog` resuelvan igual que
   dentro del contenedor del orquestador real (que corre con `backend/`
   copiado como cwd).
4. Propaga el exit code de `main.py`. Si falla, `run.sh` falla visible con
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
puede necesitar descargar un diccionario desde una URL externa la primera
vez que se instancia para el idioma configurado. Si el cluster no tiene
salida a internet, el paso va a fallar recién ahí (por mensaje, no tira
abajo la corrida — ver "Manejo de errores" más abajo), pero al menos el aviso
queda en el log desde el arranque. `libreria: spellchecker` no tiene esta
dependencia: empaqueta sus diccionarios.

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
contadores de `procesados`/`fallidos` quedan en cada línea de progreso del
log y en el evento final `preprocesamiento_completo`, para poder ver después
cuántas filas necesitan revisión manual.

Códigos de salida de `main.py` (y por lo tanto de `run.sh`, que los
propaga):

| Código | Motivo |
|---|---|
| `0` | Corrida terminada (puede haber filas fallidas individuales; el proceso en sí no falló). |
| `1` | Archivo de configuración inválido: YAML mal formado, falta `pipeline.steps`, o un paso referencia un `modulo` que no existe en código. También `--batch-size` inválido. |
| `2` | CSV de entrada inexistente o sin las columnas requeridas. |
| `3` | Error inesperado durante el procesamiento (no clasificado en los dos anteriores). |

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