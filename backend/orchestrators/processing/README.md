# orchestrators/processing

[← Volver al índice](../../../README.md#mapa-de-la-documentación)

El ciclo está entero: cola, lock, cierre, recuperación y logs, y el ejecutor de
preprocesamiento y de modelos de tópicos.

Dispara **por demanda**. La tabla `run` es su cola de trabajo: la API inserta una
fila en `READY` cuando el usuario encola una corrida desde el frontend, y este
proceso levanta la primera que encuentre. No expone puerto ni recibe pedidos.

Se encarga de tres cosas: preprocesamiento, modelos de tópicos y evaluación.
Importa [`lib/db_manager`](../../lib/db_manager/README.md), [`lib/preprocessing`](../../lib/preprocessing/README.md), [`lib/nlp_processor`](../../lib/nlp_processor/README.md) y
[`lib/evaluation`](../../lib/evaluation/README.md).

## Selección de tareas

```sql
SELECT * FROM run WHERE status_r = 'READY' ORDER BY id_r LIMIT 1
```

Las corridas del cluster (la casilla "Ejecutar en el cluster" al encolar) nacen
en `INTERRUPTED` con `params_r.cluster = true`, así que no se toman: se exportan,
se corren con [`cluster_preprocessing`](../cluster/cluster_preprocessing/README.md) y [`cluster_modeling`](../cluster/cluster_modeling/README.md), y las cierra en
`FINISHED` el importador de la API. Reintentarlas las pasa a `READY` y entonces sí
corren acá.

Un solo worker por contenedor, así que tomar la tarea es un `UPDATE` a `RUNNING`
y listo. Si algún día corren varios en paralelo, esto necesita un heartbeat.

## Qué corre cada run

No hay columna de tipo: **el tipo es implícito**.

| | |
|---|---|
| `id_mi IS NULL` | corrida de sólo preprocesamiento |
| `id_mi` con valor | corrida de modelo |

`id_ss` apunta al snapshot contra el que corre; en NULL, corre contra todo lo que
haya en la base. `params_r` lleva el resto de la configuración, incluido el rango
de fechas de mensajes a usar.

Los dos filtros son complementarios y conviene no confundirlos: el snapshot dice
**qué había cargado** (corta por orden de inserción), `params_r` dice **qué
ventana temporal usar** (corta por fecha del mensaje). Para preprocesamiento,
`crud.mensajes_para_run` ya aplica los dos junto con un tercer filtro
implícito: excluye lo que ese `id_pp` ya procesó, para que retomar un run
interrumpido no repita trabajo.

Las claves de `params_r` que definen qué mensajes entran, todas opcionales:

| Clave | Qué filtra |
|---|---|
| `fecha_inicio` / `fecha_fin` | Rango por fecha del mensaje (ISO), con los dos días incluidos. |
| `idiomas` | Lista de idiomas detectados; puede traer `sin_detectar`. |
| `prob_min` / `prob_max` | Confianza de la detección de idioma. |
| `foros` | Lista de `id_f` incluidos: las fuentes del run. |

Sin `foros` entran todos los foros de todas las redes. Se guardan foros y no
redes: que una red entre entera, en parte o nada sale de comparar la lista con
los foros que la red tiene. La lista es de **incluidos**, así que un foro que se
agrega después no entra en un run que ya la tiene; y vacía no es "todos" sino
ninguno, por lo que la API no deja crear un run así.

Los mismos filtros valen para el run de modelo (`crud.mensajes_limpios_para_run`),
para el conteo que muestra "Encolar tarea" y para lo que se exporta al cluster:
si alguno de los cuatro mirara otro universo, el número de la pantalla dejaría de
describir lo que corre.

Además, `cluster` marca las corridas que se ejecutan en el cluster (ver
arriba). No filtra mensajes.

## Cómo se arma una corrida de preprocesamiento

El preprocesamiento corre siempre, tenga o no modelo el run. Lo hace
`_ejecutar_preprocesamiento`:

```python
_, pasos_db = crud.obtener_pipeline_con_pasos(session, run.id_pp)
pasos = from_db_steps(pasos_db)           # lib/preprocessing/pipeline.py

while True:
    lote = crud.mensajes_para_run(session, run).limit(TAMAÑO_LOTE).all()
    if not lote:
        break
    versiones = [(m.id_m, apply(m.message_m, pasos)) for m in lote]
    crud.guardar_versiones_mensajes(session, run.id_pp, versiones)
    session.commit()  # un commit por lote, no uno por mensaje ni uno solo al final
```

Cada vuelta pide el lote de nuevo en vez de sostener un cursor con `yield_per`:
un cursor server-side no sobrevive al `commit()` de la vuelta anterior, y con
ese patrón sólo se procesaba el primer lote. Como `mensajes_para_run` excluye lo
que ya tiene versión para el pipeline, cada pedido trae lo que falta.

`apply()` no sabe nada de la base a propósito (ver
`lib/preprocessing/pipeline.py`); `crud` es lo único que la toca. El tamaño
de lote es una elección del ejecutor, no algo que `mensajes_para_run` fije.

## Cómo se ejecuta una corrida de modelo

Con `id_mi` con valor, después del preprocesamiento, `_ejecutar_modelo` lee los
textos limpios del run (`crud.mensajes_limpios_para_run`, filtrados por snapshot,
fechas, idiomas, foros y `id_pp`) y se los pasa junto con sus `id_m` e `id_t` a
`ejecutar_modelo` de `lib/nlp_processor`. Esa función no sabe nada de la base:
si `config.unidad == "hilo"`, agrupa los mensajes por `id_t`, entrena (guarda
`MODELOS_DIR/modelo_{id_mi}`, un `.pkl` o un directorio según el modelo) o carga
el modelo entrenado si `is_training_r` es falso, infiere y expande el tópico y
score de cada hilo a sus mensajes (`id_m`). Es la misma función que usa el
ejecutor del cluster, para que un modelo dé lo mismo por los dos caminos.

`params_mi` de la instancia se divide en dos (`separar_config`):

| Clave | Qué es |
|---|---|
| `unidad` | Qué es un documento: `"mensaje"` (default en BTM y BERTopic) o `"hilo"` (default en LDA: concatena los mensajes limpios de cada `id_t` ordenados por `id_m`). |
| `derivar_hilos` | Si además de `message_dt` se calcula `thread_dt` promediando los scores de los mensajes del hilo. Por defecto `true` (y en `unidad == "hilo"` se fuerza a `true` para que `thread_dt` reciba la asignación del hilo). |
| `embeddings` | Modelo de HuggingFace para los modelos que necesitan embeddings (BERTopic). Se calculan sobre los textos del run y se guardan en `MODELOS_DIR/embeddings/<modelo>_<huella>/`, uno por modelo de embeddings y textos: los runs que embeben lo mismo, como las tareas de una grilla, los calculan una sola vez. |
| `embeddings_largos` | Qué hacer con un mensaje más largo de lo que lee el modelo de embeddings: `cortar` (por defecto) o `promediar` los vectores de sus tramos. Ver "Embeddings" en el README de `lib/nlp_processor`. |
| cualquier otra | Hiperparámetro del algoritmo: va tal cual al constructor de la clase. |

Qué se guarda:

- **`dynamic_topics`**: una fila por tópico del run, con nombre, palabras clave con
  su peso, el índice del tópico dentro del modelo y una marca de outlier. Es
  upsert por `(id_r, topic_idx_dt)`, así que reintentar no duplica.
- **`message_dt`**: el tópico asignado a cada mensaje y su score (`probability_mdt`).
  El score es el que da el modelo: en BTM, BDP, LDA, GSDMM y el ETM es P(z|d); otros
  modelos usan otra medida, así que no son comparables entre modelos. Cuando
  `unidad == "hilo"`, cada mensaje recibe el tópico y el score asignado a su hilo.
- **`thread_dt`**: el promedio de los scores de los mensajes del hilo asignados a
  cada tópico (cuando `unidad == "hilo"`, como todos los mensajes del hilo tienen
  el mismo tópico y score, ese promedio coincide exactamente con la probabilidad
  del hilo). Se omite con `derivar_hilos` en falso.

Lo guarda `crud.guardar_resultado_modelo`, la misma función que usa el importador
de resultados del cluster. Las asignaciones se asocian a los tópicos por el
**índice** que usa el modelo, no por el orden en que se insertaron.

## Evaluaciones

La tabla `evaluation` es una segunda cola: la API inserta `(id_r, id_em)` en
`READY` y este proceso la levanta. **Se atienden antes que los runs**: tardan
segundos y hay alguien esperando en la página de Tópicos; detrás de un run de
horas quedarían colgadas.

Por cada una, `_evaluation_cycle` carga con `crud` sólo lo que el método pide,
llama a `lib/evaluation` y guarda el resultado en `results_ev`. Si falla, cierra
en `ERROR` y el motivo queda en el log y en `results_ev.error`. Ver
`lib/evaluation/README.md`.

Cuando sube `RESULTS_VERSION`, `recalcular_evaluaciones.py` (en esta carpeta)
vuelve a encolar, a través de la API y todas de una vez, las evaluaciones de
versiones anteriores de todos los runs. Es idempotente y sólo usa la librería
estándar:

```bash
python backend/orchestrators/processing/recalcular_evaluaciones.py --dry-run
python backend/orchestrators/processing/recalcular_evaluaciones.py
```

Mientras dura el recálculo, los runs encolados se ven sin métricas (recalcular
borra el resultado anterior) y no arranca ningún run de modelo. El orquestador
hace una evaluación por ciclo y espera `INTERVALO_SEGUNDOS` entre ciclos, así
que esa espera suele pesar más que el cálculo. Se recomienda bajarla a 1 para
 la ejecución y luego retornarla al valor normal

## Estados

Los mismos que en `schedule`, con la misma semántica de lock y de recuperación al
arrancar. La diferencia es que un `run` es de un solo uso: no vuelve a `READY` en
el reset diario, porque no es recurrente.

## A tener en cuenta

- **La imagen es pesada.** Las dependencias de `nlp_processor` (torch, que
  usan BERTopic y el ETM, sentence-transformers, bertopic) son parte de por qué
  este orquestador tiene imagen propia. `torch` se instala desde el índice de
  PyTorch para CPU: sin GPU, la variante de PyPI suma varios GB de CUDA que no se
  usan.
- **Los modelos entrenados y los embeddings quedan en `modelos/`** (dentro de esta
  carpeta, por el bind-mount; ignorada por git). Los embeddings pesan: ~1,5 GB por
  millón de mensajes con un modelo de 384 dimensiones, uno por corrida.
- **Los modelos de HuggingFace** (el de embeddings de BERTopic) se bajan una vez al volumen `modelos_cache` (`HF_HOME=/cache/huggingface`,
  en el Dockerfile), que sobrevive a los rebuilds.
- **Preprocesar un corpus entero no es un trabajo nocturno, es un backfill.**
  `mensajes_para_run` excluye lo ya procesado por el `id_pp` del run, así que un
  backfill que se corta a la mitad se puede volver a encolar sin reprocesar lo
  que ya estaba.
- **Las listas de palabras siguen fuera de la base.** `params_p` guarda la
  referencia al diccionario, no el diccionario. Si apunta a un archivo que cambia
  sin dejar rastro, dos corridas con el mismo `id_pp` dejan de ser comparables y
  nada en la base lo indica.
