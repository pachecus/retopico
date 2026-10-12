# orchestrators/processing

El ciclo está entero: cola, lock, cierre, recuperación y logs, y el ejecutor de
preprocesamiento y de modelos de tópicos.

Dispara **por demanda**. La tabla `run` es su cola de trabajo: la API inserta una
fila en `READY` cuando el usuario encola una corrida desde el frontend, y este
proceso levanta la primera que encuentre. No expone puerto ni recibe pedidos.

Se encarga de tres cosas: preprocesamiento, modelos de tópicos y evaluación.
Importa `lib/db_manager`, `lib/preprocessing`, `lib/nlp_processor` y
`lib/evaluation`.

## Selección de tareas

```sql
SELECT * FROM run WHERE status_r = 'READY' ORDER BY id_r LIMIT 1
```

Las corridas del cluster (la casilla "Ejecutar en el cluster" al encolar) nacen
en `INTERRUPTED` con `params_r.cluster = true`, así que no se toman: se exportan,
se corren con `processing_standalone` y `modeling_standalone`, y las cierra en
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

## Cómo se arma una corrida de preprocesamiento

Con `id_mi IS NULL`, lo que `ejecutar()` tiene que hacer —hoy stub, ver más
abajo— es:

```python
pipeline, pasos_db = crud.obtener_pipeline_con_pasos(session, run.id_pp)
pasos = from_db_steps(pasos_db)           # lib/preprocessing/pipeline.py

for lote in chunked(crud.mensajes_para_run(session, run).yield_per(1000), 1000):
    versiones = [(m.id_m, apply(m.message_m, pasos)) for m in lote]
    crud.guardar_versiones_mensajes(session, run.id_pp, versiones)
    session.commit()  # un commit por lote, no uno por mensaje ni uno solo al final
```

`apply()` no sabe nada de la base a propósito (ver
`lib/preprocessing/pipeline.py`); `crud` es lo único que la toca. El tamaño
de lote es una elección del ejecutor, no algo que `mensajes_para_run` fije.

## Cómo se ejecuta una corrida de modelo

Con `id_mi` con valor, después del preprocesamiento, `_ejecutar_modelo` lee los
textos limpios del run (`crud.mensajes_limpios_para_run`, filtrados por snapshot,
fechas y `id_pp`) y se los pasa a `ejecutar_modelo` de `lib/nlp_processor`. Esa
función no sabe nada de la base: instancia la clase, entrena (guarda
`MODELOS_DIR/modelo_{id_mi}`, un `.pkl` o un directorio según el modelo) o carga
el modelo entrenado si `is_training_r` es falso, infiere y devuelve tópicos y
asignaciones en memoria. Es la misma función que usa el ejecutor del cluster,
para que un modelo dé lo mismo por los dos caminos.

`params_mi` de la instancia se divide en dos (`separar_config`):

| Clave | Qué es |
|---|---|
| `unidad` | Qué es un documento. Hoy solo `mensaje`. |
| `derivar_hilos` | Si además de `message_dt` se calcula `thread_dt` a partir de los mensajes. Por defecto `true`. |
| `embeddings` | Modelo de HuggingFace para los modelos que necesitan embeddings (BERTopic). Se calculan sobre los textos del run y se guardan en `MODELOS_DIR/embeddings/run_{id_r}/`. |
| cualquier otra | Hiperparámetro del algoritmo: va tal cual al constructor de la clase. |

Qué se guarda:

- **`dynamic_topics`**: una fila por tópico del run, con nombre, palabras clave con
  su peso, el índice del tópico dentro del modelo y una marca de outlier. Es
  upsert por `(id_r, topic_idx_dt)`, así que reintentar no duplica.
- **`message_dt`**: el tópico asignado a cada mensaje y su score. El score es el
  que da el modelo: en BTM es P(z|d); otros modelos usan otra medida, así que no
  son comparables entre modelos.
- **`thread_dt`**: el promedio de los scores de los mensajes del hilo asignados a
  cada tópico. Se omite con `derivar_hilos` en falso.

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

## Estados

Los mismos que en `schedule`, con la misma semántica de lock y de recuperación al
arrancar. La diferencia es que un `run` es de un solo uso: no vuelve a `READY` en
el reset diario, porque no es recurrente.

## A tener en cuenta

- **La imagen es pesada.** Las dependencias de `nlp_processor` (torch,
  sentence-transformers, bertopic) son parte de por qué este orquestador tiene
  imagen propia. `torch` se instala desde el índice de PyTorch para CPU: sin GPU,
  la variante de PyPI suma varios GB de CUDA que no se usan.
- **Los modelos entrenados y los embeddings quedan en `modelos/`** (dentro de esta
  carpeta, por el bind-mount; ignorada por git). Los embeddings pesan: ~1,5 GB por
  millón de mensajes con un modelo de 384 dimensiones, uno por corrida.
- **Los modelos de HuggingFace** (el de embeddings de BERTopic y los del modelo
  LLM) se bajan una vez al volumen `modelos_cache` (`HF_HOME=/cache/huggingface`,
  en el Dockerfile), que sobrevive a los rebuilds.
- **Preprocesar un corpus entero no es un trabajo nocturno, es un backfill.**
  `mensajes_para_run` excluye lo ya procesado por el `id_pp` del run, así que un
  backfill que se corta a la mitad se puede volver a encolar sin reprocesar lo
  que ya estaba.
- **Las listas de palabras siguen fuera de la base.** `params_p` guarda la
  referencia al diccionario, no el diccionario. Si apunta a un archivo que cambia
  sin dejar rastro, dos corridas con el mismo `id_pp` dejan de ser comparables y
  nada en la base lo indica.

## Changelog

### Traducción de la API de `lib/preprocessing` al inglés

Los nombres de función de la librería de preprocesamiento estaban en
español. Se tradujeron al inglés para alinearlos con el resto de la base de
código (el ORM ya usa nombres en inglés: `Preprocessing`, `PipelineSequence`,
etc.) y evitar mezclar los dos idiomas en la firma pública de un mismo
módulo. Los comentarios y docstrings se mantuvieron en español; sólo
cambiaron identificadores de código (funciones, parámetros y variables).

Este orquestador es el único consumidor de `lib/preprocessing` fuera de la
propia librería, así que el cambio se reflejó acá también:

| Antes (`lib/preprocessing`) | Ahora |
|---|---|
| `aplicar(texto, pasos)` | `apply(text, steps)` |
| `desde_pasos_db(pasos_db)` | `from_db_steps(db_steps)` |
| `disponibles()` | `available()` |
| `obtener(clave)` | `get(key)` |

En `main.py` se actualizaron el import (`from lib.preprocessing import
apply, from_db_steps`) y las dos llamadas dentro de
`_ejecutar_preprocesamiento`. No cambió ninguna lógica ni el contrato con la
base: las claves que vive dentro de `params_p` (`modulo`, `archivo`,
`libreria`, `idioma`, etc.) siguen siendo las mismas, así que ningún dato ya
cargado en el catálogo (tabla `preprocessing`) necesita migrarse.

Las claves de registro de cada paso (`"identity"`, `"clean_noise"`,
`"delete_stopwords"`, `"normalize_orthography"`, `"dictionary_filter"`) no
cambiaron: ya estaban en inglés y son las que `params_p['modulo']` debe
seguir referenciando. El detalle completo de la traducción interna de la
librería (nombres de funciones auxiliares, variables locales, etc.) está en
el README de `lib/preprocessing`.

### Alta de los pasos en el catálogo

Los cinco pasos que ya existen en código (`identity`, `clean_noise`,
`delete_stopwords`, `normalize_orthography`, `dictionary_filter`) todavía no
tienen fila propia en la tabla `preprocessing`. El README de
`lib/preprocessing` incluye los `INSERT` necesarios para darlos de alta,
listos para correr contra la base antes de encolar la primera corrida de
preprocesamiento versionado.