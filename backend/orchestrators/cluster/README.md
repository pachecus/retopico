# cluster

[← Volver al índice](../../../README.md#mapa-de-la-documentación)

Lanza en ClusterUY una tarea encolada con "Ejecutar en el cluster": el
preprocesamiento, el modelo, o los dos encadenados. Es la capa de SLURM y nada
más. No preprocesa ni modela por su cuenta: arma las rutas de la corrida, pide
los recursos y llama a los dos ejecutores standalone, que son los que hacen el
trabajo.

```
lanzar.sh 26
 ├─ preprocesar.sbatch 26 ──> processing_standalone/run.sh ──> limpia los textos
 └─ modelo.sbatch 26 ──────> modeling_standalone/run.sh ───> entrena el modelo
```

| Archivo | Qué hace |
|---|---|
| `preparar_modelos.sh --verificar <ID>` | Dice qué modelos de HuggingFace de la corrida faltan en el caché. Con `--instalar`, deja en el caché uno subido desde la PC. |
| `lanzar.sh <ID>` | Mira la configuración de la corrida y lanza lo que haga falta. Se corre a mano. |
| `preprocesar.sbatch <ID>` | Job de SLURM del preprocesamiento. |
| `modelo.sbatch <ID> [CSV]` | Job de SLURM del modelo. Al final comprime el resultado en el `.zip` que se importa. |
| `correo.sh` | Los correos de inicio y fin que mandan los dos ejecutores. No se corre: lo cargan sus `run.sh`. |
| `entorno.sh` | Carga el `.env` de la raíz del repo (ej. `GEMINI_API_KEY`) en el entorno del job. No se corre: lo carga `modeling_standalone/run.sh`. |

Ninguno se edita por corrida: todo sale del ID.

## El recorrido de una tarea

No hace falta escribir ningún comando a mano: en la tarjeta de la tarea, dentro
de "Correr en el cluster", el botón **Preparar archivos** revisa cuánto está
preprocesado y muestra cada paso con lo que hace falta: los archivos para
bajar, los comandos listos para copiar (con tu usuario y tu carpeta de
descargas, `CLUSTER_USUARIO` y `CLUSTER_CARPETA_LOCAL` en el `.env`) y, al
final, dónde subir los resultados. Los pasos son:

1. Desde la tarjeta de la tarea en el frontend se bajan el CSV y la
   configuración (`run_<ID>_config.yaml`).
2. Se suben a `~/proyect/input/` del cluster.
3. Si la tarea corre un modelo que usa HuggingFace (el LLM, los embeddings de
   BERTopic), sus modelos tienen que estar en el caché del cluster: se llevan
   desde la PC con `scp` (ver "Los modelos de HuggingFace"). Después, en el
   login, se lanza:
   ```bash
   bash ~/proyect/uy-social-topic-modeling/backend/orchestrators/cluster/lanzar.sh <ID>
   ```
4. Cuando terminan los jobs, se bajan los resultados de `~/proyect/output/` y se
   importan desde la misma tarjeta.

`lanzar.sh` decide qué correr según la configuración, que la API arma mirando
cuánto de la tarea ya está preprocesado en la base:

- **Trae `pipeline:` y `modelo:`**: falta preprocesar. Lanza el preprocesamiento
  sobre los mensajes crudos y el modelo encadenado
  (`--dependency=afterok`), que arranca solo cuando el primero termina bien. Si
  el preprocesamiento falla, SLURM cancela el modelo en vez de dejarlo en cola
  para siempre.
- **Trae solo `modelo:`**: el preprocesamiento ya estaba hecho en la base. Lanza
  solo el modelo, sobre los textos limpios.
- **Trae solo `pipeline:`**: una tarea de solo preprocesamiento.

Si falta el archivo que corresponde (por ejemplo, se subió el CSV de textos
cuando hay que preprocesar), frena antes de mandar nada y dice cuál subir.

### Inferencia

Una instancia que ya se entrenó genera tareas de inferencia: usan el modelo
entrenado sobre textos nuevos en vez de entrenar otro (`entrenar: false` en la
configuración). Para eso el job necesita ese modelo, y la configuración dice qué
tarea lo entrenó (`run_entrenamiento`). El modelo puede ir y venir entre tu PC y
el cluster:

- **Entrenado en el cluster:** `lanzar.sh` lo busca en la salida de esa tarea,
  `~/proyect/output/run_<tarea de entrenamiento>_modelo/` (`modelo.pkl` en BTM,
  BDP, LDA, GSDMM y LLM, la carpeta `modelo/` en BERTopic y en el ETM).
- **Entrenado en tu PC:** los pasos de la tarjeta suman bajarlo (de la carpeta
  `modelos/` del orquestador, vía la API) y subirlo a `~/proyect/input/` como
  `modelo_<instancia>.pkl`, o `modelo_<instancia>.zip` si es una carpeta
  (BERTopic, ETM), que el job descomprime antes de usar.
- **Para inferir en tu PC con un modelo entrenado en el cluster:** cada
  entrenamiento deja además `run_<ID>_modelo_entrenado.zip`, y la tarjeta de esa
  tarea (ya terminada) tiene "Traer el modelo entrenado a tu PC": el `scp` para
  bajarlo y dónde importarlo. Queda donde lo busca el orquestador local.

Si el modelo no está en ninguno de esos lugares (por ejemplo, porque se borró la
salida de la tarea de entrenamiento y no se había traído a la PC), `lanzar.sh`
frena antes de lanzar nada y dice dónde subirlo.

En una tarea encadenada se importan los dos resultados: el CSV procesado guarda
los textos limpios en la base, y el `.zip` guarda los tópicos y cierra la tarea.
**Primero el CSV**: la API rechaza el `.zip` mientras falte preprocesamiento,
porque una tarea cerrada ya no muestra el importador del CSV y quedaría con
tópicos pero sin sus textos. Si una quedó así de antes, su tarjeta tiene la
sección "Importar el preprocesamiento", que revisa qué falta y ofrece el import.

## Una grilla entera

Una grilla de hiperparámetros (página **🔢 Grid search** del frontend) es un
conjunto de tareas de entrenamiento que comparten corpus y pipeline, una por
combinación. Cada una sigue teniendo su tarjeta en Tareas, pero la página de la
grilla da los pasos para todas juntas, con los mismos `lanzar.sh` y `.sbatch`:

1. **Preparar archivos** revisa que el corpus esté preprocesado entero con el
   pipeline de la grilla. Si no, no sigue: hay que correr antes una tarea de solo
   preprocesamiento con el mismo corpus y pipeline. Así va al cluster solo el
   modelo, y no un preprocesamiento por tarea sobre los mismos mensajes.
2. Se bajan un solo `run_<primer ID>_textos.csv`, que sirve para todas porque el
   corpus es el mismo, y `grilla_<nombre>_configs.tar` con el
   `run_<ID>_config.yaml` de cada una. Va en `.tar` y no en `.zip` porque el
   login no tiene `unzip`.
3. Un solo `scp` sube los dos. En el login, el bloque que da la página extrae el
   `.tar`, enlaza el CSV con el nombre de cada tarea (`ln`, sin copiarlo) y llama
   a `lanzar.sh` con cada ID. Si a una le falta algo, `lanzar.sh` lo dice y el
   bloque sigue con la próxima. Las tareas que usan el mismo modelo de embeddings
   (en BERTopic, todas las combinaciones con el mismo `embeddings`) van encadenadas,
   una línea por grupo (ver abajo).
4. Al terminar, `tar` junta los `run_<ID>_modelo.zip` en `grilla_<nombre>.tar`;
   si alguna falló, avisa que no encuentra su `.zip` y junta las demás. Un `scp`
   lo baja a `<nombre>\`, dentro de la carpeta local, para no llenarla
   con los resultados de cada grilla. Desde la página de la grilla se importa
   el `.tar` entero, sin descomprimirlo, o los `.zip` sueltos después de
   extraerlos; en los dos casos cada uno va a su tarea por el ID del nombre.

`<nombre>` es el de la grilla en minúsculas, con lo que no sea letra o número
cambiado por `-`.

### Los embeddings se calculan una vez por grupo

Todas las tareas de una grilla embeben los mismos textos, así que las que usan el
mismo modelo de embeddings necesitan los mismos vectores: el mismo texto con el
mismo modelo da siempre el mismo vector (ver "Embeddings" en el README de
`lib/nlp_processor`). `modelo.sbatch` los guarda en `~/proyect/embeddings/`, un
subdirectorio por modelo y textos, y una tarea que encuentra el cálculo hecho lo
reutiliza. Con bge-m3, que en CPU calcula unos pocos mensajes por segundo, son
horas por grilla que no se repiten.

Dos tareas que calculan el mismo subdirectorio a la vez lo romperían. Por eso, de
cada grupo, el bloque lanza primero una tarea y las demás con
`DEPENDE_DE=<su job>`: arrancan recién cuando la primera terminó bien, con los
embeddings hechos. `lanzar.sh` anota el job de cada tarea en
`~/proyect/logs/modelo-<ID>.job`, que es de donde el bloque lo lee.

- **Si la primera falla**, SLURM cancela las demás del grupo. Se relanza la
  primera (`bash lanzar.sh <ID>`: si los embeddings quedaron a medias, se
  retoman) y, cuando termine, las demás.
- **Para relanzar una de las demás mientras la primera sigue corriendo**,
  `DEPENDE_DE=$(cat ~/proyect/logs/modelo-<ID de la primera>.job) bash lanzar.sh <ID>`.
  Sin eso, se pondría a calcular los mismos embeddings a la vez.
- **El espacio**: cada cálculo pesa unos 4 KB por mensaje con un modelo de 1024
  dimensiones (bge-m3), unos 260 MB para una semana de 64 mil mensajes, y la mitad
  con MiniLM. No se borran solos: `du -sh ~/proyect/embeddings/*` dice cuánto ocupa
  cada uno, y se pueden borrar cuando ya no se va a correr nada sobre esos textos.

Va en el HOME y no en `/scratch` porque `/scratch` es de cada nodo, y las tareas
de un grupo caen en nodos distintos.

## Nombres de archivo

Una sola convención por ID de corrida. Las entradas son las que exporta el
frontend tal cual; las salidas las fija esta carpeta, y así el modelo encuentra
solo lo que dejó el preprocesamiento.

| Archivo | Dónde | Qué es |
|---|---|---|
| `run_<ID>_mensajes.csv` | `~/proyect/input/` | Mensajes crudos, para preprocesar |
| `run_<ID>_textos.csv` | `~/proyect/input/` | Textos ya limpios en la base, para ir directo al modelo |
| `run_<ID>_config.yaml` | `~/proyect/input/` | Pipeline y/o modelo de la corrida |
| `run_<ID>_procesado.csv` | `~/proyect/output/` | Salida del preprocesamiento, y entrada del modelo si van encadenados |
| `run_<ID>_modelo/` | `~/proyect/output/` | Resultado completo del modelo (incluye el modelo entrenado) |
| `run_<ID>_modelo.zip` | `~/proyect/output/` | Lo que se importa: `manifest.json`, `topics.json` y `assignments.csv` |
| `preproc-<ID>-<job>.out`, `modelo-<ID>-<job>.out` | `~/proyect/logs/` | Logs de SLURM |
| `modelo-<ID>.job` | `~/proyect/logs/` | El job del modelo de la corrida, para que otra lo espere (`DEPENDE_DE`) |
| `<modelo>_<huella>/` | `~/proyect/embeddings/` | Embeddings de unos textos con un modelo, compartidos entre las corridas que embeben lo mismo |
| `grilla_<nombre>_configs.tar` | `~/proyect/input/` | Las configuraciones de todas las tareas de una grilla |
| `grilla_<nombre>.tar` | `~/proyect/output/` | Los `run_<ID>_modelo.zip` de una grilla, para bajarlos juntos |

## Correos

Con `NOTIFICAR_A` exportada en el cluster (ver "Lo que tiene que estar en el
cluster"), cada job avisa al arrancar y al terminar: `lanzar.sh` la hereda de la
sesión, `sbatch` se la pasa a los jobs y los dos ejecutores la leen. Al lanzar,
`lanzar.sh` dice a qué dirección van, o que no hay ninguna. Para una corrida
puntual a otra dirección, `NOTIFICAR_A=otro@... bash lanzar.sh <ID>`. El de fin
trae el log de SLURM y, si terminó bien y no pesa más de `ADJUNTO_MAX_MB` (10 por
defecto), el resultado: el CSV procesado comprimido o el `run_<ID>_modelo.zip`,
que se puede importar directo desde el correo sin bajarlo con `scp`. El
mecanismo es `correo.sh`; lo que trae cada correo está en el README de
[processing_standalone](../processing_standalone/README.md#correos-de-inicio-y-fin)
y en el de [modeling_standalone](../modeling_standalone/README.md#correos).

## Lo que tiene que estar en el cluster

La estructura del [README de processing_standalone](../processing_standalone/README.md#estructura-de-carpetas-esperada),
con el repo clonado en `~/proyect/uy-social-topic-modeling`:

```
~/proyect/
├── input/  output/  logs/
├── uy-social-topic-modeling/   # el clon del repo
├── python311.sif               # la imagen de Python de los dos ejecutores
├── hf_cache/                   # los modelos de HuggingFace ya bajados (embeddings, LLM)
└── wheels/repaired/            # el wheel de bitermplus (solo para el setup)
```

Para entrenar un ETM con `embeddings_palabras: archivo`, además, el archivo de
vectores dentro del clon, en `backend/lib/nlp_processor/vectores/` (no se
versiona; ver el [README de nlp_processor](../../lib/nlp_processor/README.md#vectores-pre-entrenados-embeddings_palabras-archivo)).
Se sube una vez desde la PC (el directorio no viene con el clon, porque git no
versiona directorios vacíos):

```bash
ssh <usuario>@<login del cluster> 'mkdir -p ~/proyect/uy-social-topic-modeling/backend/lib/nlp_processor/vectores'
scp cc.es.300.vec.gz <usuario>@<login del cluster>:~/proyect/uy-social-topic-modeling/backend/lib/nlp_processor/vectores/
```

Una inferencia no lo necesita: los vectores quedan dentro del modelo entrenado.

Para los correos de los jobs, tu dirección exportada una vez en el `~/.bashrc`
del cluster (opcional; cada uno pone la suya en su cuenta):

```bash
echo 'export NOTIFICAR_A=tu@fing.edu.uy' >> ~/.bashrc && source ~/.bashrc
```

El panel lo muestra como un paso marcado "solo la primera vez", antes de lanzar.
`echo $NOTIFICAR_A` confirma que ya está.

Y el entorno de cada ejecutor armado una vez con su `run.sh --setup`: ver el
[README de processing_standalone](../processing_standalone/README.md) y el de
[modeling_standalone](../modeling_standalone/README.md). Los `.sbatch` dan todo
eso por hecho.

### Los modelos de HuggingFace

Los nodos corren sin red (`HF_HUB_OFFLINE=1`), así que los modelos que usa una
corrida (el LLM, el de embeddings de BERTopic) tienen que estar en `hf_cache/`
antes de lanzar. **Se llevan desde la PC con `scp`: el cluster no los baja.** Con
BERTopic hace falta una sola vez; cada LLM nuevo que se prueba se lleva aparte.

1. En el login, ver cuáles faltan (`falta <modelo>`; sin salida, están todos):
   ```bash
   bash ~/proyect/uy-social-topic-modeling/backend/orchestrators/cluster/preparar_modelos.sh --verificar <ID>
   ```
   `lanzar.sh` corre la misma revisión y no manda nada si falta alguno.
2. En la PC, con el `.venv` del proyecto, bajar cada uno que falte:
   ```powershell
   python -c "from huggingface_hub import snapshot_download; snapshot_download('<modelo>', local_dir=r'<carpeta>')"
   ```
   `<modelo>` es el id del Hub (por ejemplo `Qwen/Qwen2.5-1.5B-Instruct`) y
   `<carpeta>`, el mismo id con `--` en vez de `/` (`Qwen--Qwen2.5-1.5B-Instruct`).
   Los modelos con licencia (Gemma, Llama) necesitan antes `$env:HF_TOKEN="<tu token>"`,
   de una cuenta que la haya aceptado en la página del modelo.

   Muchos repos traen los mismos pesos en varios formatos, y `snapshot_download`
   los baja todos: `paraphrase-multilingual-mpnet-base-v2` ocupa 3,2 GB entre
   `model.safetensors`, `pytorch_model.bin` y `tf_model.h5`, cuando con uno alcanza.
   Si la carpeta del modelo en el Hub tiene `model.safetensors`, se saltean los demás
   agregando `ignore_patterns=['pytorch_model.bin', '*.h5', '*.msgpack', 'onnx/*', '*.onnx', 'openvino/*']`
   a la llamada. Si solo tiene `pytorch_model.bin` (como `BAAI/bge-m3`), ese no se
   saltea: `ignore_patterns=['onnx/*', '*.onnx']`.
3. Subir la carpeta:
   ```powershell
   scp -P 10022 -r <carpeta> <usuario>@cluster.uy:proyect/input/
   ```
4. En el login, dejarla en el caché, en el formato que `transformers` resuelve sin
   red (`refs/main` y `snapshots/<versión>/`):
   ```bash
   bash ~/proyect/uy-social-topic-modeling/backend/orchestrators/cluster/preparar_modelos.sh --instalar <modelo> ~/proyect/input/<carpeta>
   ```

`preparar_modelos.sh <ID>` sin `--verificar` intenta bajarlos desde el login con
`curl`: no es el camino que usamos.

El prompt del modelo LLM no hace falta subirlo: el YAML que exporta la API lo
trae completo en los parámetros de la instancia, porque el catálogo de prompts no
está en el repo.

## Relanzar

Relanzar el mismo ID es seguro, y es la forma de seguir después de un corte:

- **El preprocesamiento corre siempre retomando** (`REANUDAR=1`). Sin nada
  previo arranca de cero; si se cortó (por tiempo, o con `scancel`) sigue desde
  el último checkpoint; si ya estaba completo no hace nada y el modelo usa esa
  salida. Si el pipeline cambió desde la corrida anterior, frena en vez de
  mezclar las dos.
- **El modelo se rehace entero** (`--sobrescribir`).

Para preprocesar de cero una corrida que ya tiene salida, hay que borrar a mano
`run_<ID>_procesado.csv` (y su `.parcial` y `.checkpoint.json`, si quedaron).

Seguro no quiere decir que no duplique: `lanzar.sh` no mira la cola de SLURM, y
relanzar un ID que todavía está corriendo manda un segundo job que escribe la
misma salida. En una grilla, eso pasa si se vuelve a pegar el bloque entero
porque falló una sola tarea. Para esa, `lanzar.sh <ID>` con su ID.

## Recursos

| Job | CPUs | Memoria | Tiempo |
|---|---|---|---|
| Preprocesamiento | 1 | 4 GB | 12 h |
| Modelo | 8 | 16 GB | 4 h |

Alcanzan para un rango de semanas. Para una corrida más grande no se edita el
`.sbatch`: se lanza el job a mano con los recursos pisados, por ejemplo
`sbatch --time=48:00:00 preprocesar.sbatch <ID>`.

Para el job del modelo, `lanzar.sh` acepta `MEM_MODELO` y `TIEMPO_MODELO`, que
pisan solo los de ese job (el del preprocesamiento queda igual):

```bash
MEM_MODELO=32G TIEMPO_MODELO=12:00:00 bash lanzar.sh <ID>
```

El LLM es el que más memoria pide. Solo los pesos ocupan unos 4 GB por cada
1.000 millones de parámetros en `float32` y la mitad en `bfloat16` (`precision`
en la instancia):

| Modelo | `float32` | `bfloat16` | Qué pedir |
|---|---|---|---|
| 1B a 1,7B | 4 a 7 GB | 2 a 3,5 GB | lo de siempre |
| 3B a 4B | 12 a 16 GB | 6 a 8 GB | `bfloat16`, o `MEM_MODELO=32G` |
| 7B a 9B | 28 a 36 GB | 14 a 18 GB | `bfloat16` y `MEM_MODELO=32G` |

Los hilos del LLM los fija el ejecutor con los núcleos del job
(`--cpus-per-task`), aunque la instancia diga otra cosa.

## Cuándo usar los ejecutores directo

Esta carpeta cubre el caso normal: una tarea de la base, exportada desde el
frontend. Los ejecutores siguen sirviendo solos para lo que queda afuera:

- **Armar sus entornos** (`run.sh --setup`), una vez por clon del repo.
- **Correr algo que no es una tarea**: un CSV propio, en un trabajo interactivo
  o en cualquier máquina sin base, con `--input`, `--config` y la salida a mano.
- **Lo que `lanzar.sh` no hace**, como un array de SLURM con varias
  configuraciones contra el mismo CSV (ver el ejemplo en el README de
  processing_standalone).
