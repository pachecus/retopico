# evaluation

[← Volver al índice](../../../README.md#mapa-de-la-documentación)

Evaluación de los tópicos que genera un run de modelo. Librería pura: **no toca
la base**. El orquestador de procesamiento arma la entrada con `crud`, llama al
gestor y guarda lo que devuelve en `evaluation.results_ev`.

```
orchestrators/processing      toma un evaluation en READY → RUNNING
   │  crud: carga sólo lo que el método pide en `requires`
   ▼
manager.evaluate(key, data)   busca el método, lo corre, valida y arma el sobre
   │
   ▼
methods/*.py                  funciones puras (data, params) -> dict
```

## Métodos

| `name_em` | Pide | Qué mide |
|---|---|---|
| `source_flow` | `topics`, `source_counts` | Mensajes por red y foro en cada tópico, y qué tan repartido está cada tópico entre redes (entropía normalizada). Alimenta el Sankey de la página de Tópicos. |
| `topic_diversity` | `topics` | Proporción de palabras únicas entre las top 10 de todos los tópicos (Dieng et al., 2020). Baja = los tópicos se pisan. |
| `coherence_npmi` | `topics`, `texts` | NPMI promedio entre las top 10 palabras de cada tópico, sobre los textos del run (gensim). De -1 a 1; 0 es azar. Alta = las palabras del tópico aparecen juntas. |
| `coherence_cv` | `topics`, `texts` | Lo mismo con la C_V de Röder et al. (2015), de 0 a 1. Más lenta; sirve para contrastar con la NPMI. |
| `assignment_coverage` | `topics`, `assignments`, `texts` | Qué fracción de las palabras de cada mensaje está en el top de su tópico, comparada con la de un mensaje al azar. `value` es la concentración (por tópico, `lift`): 1 = igual que asignar al azar. También cuenta los mensajes que otro tópico cubriría mejor. La concentración de un tópico chico puede ser enorme (su techo, `lift_max`, es mensajes del run / mensajes del tópico), así que guarda también la concentración ajustada, `lift_normalized`: de 0 (azar) a 1 (techo), comparable entre tópicos de distinto tamaño. Negativo es peor que el azar, y no tiene piso en -1: llega a `-m/(n-m)` (m, mensajes del tópico), así que uno con el 90 % de los mensajes puede llegar a -9. Si ningún mensaje usa las palabras de un tópico (o no tiene ninguna), su concentración es 1 y su ajustada 0, el azar, y cuenta en el global. Los outliers no entran en los valores globales; cuántos mensajes quedaron ahí está en `global.messages_outlier`. |
| `topic_similarity` | `topics` | Coseno entre los pesos de las top 10 palabras de cada par de tópicos. De 0 (no comparten palabras) a 1 (mismas palabras, mismos pesos). `value` es el promedio de todos los pares; por tópico, la similitud con el que más se le parece. Baja = los tópicos no se pisan. **Usa los pesos.** |
| `coherence_npmi_weighted` | `topics`, `texts` | La NPMI de `coherence_npmi`, pero cada par de palabras pesa según el peso de las dos en el tópico. Guarda también el promedio sin pesos (`unweighted`) sobre los mismos tópicos. **Usa los pesos.** |
| `topic_embedding_minilm`, `topic_embedding_mpnet` | `topics` | **No son métricas:** ubican cada tópico en un espacio de embeddings común a todos los runs y modelos, para el mapa de tópicos de la página de comparación. Ver [Ubicación de los tópicos](#ubicación-de-los-tópicos). |

Coherencia y diversidad se leen juntas: un modelo puede tener buena coherencia
repitiendo las mismas palabras en todos los tópicos. Ninguna tiene un umbral
absoluto de "bueno"; sirven para comparar runs sobre el mismo corpus.

**Minúsculas.** Los textos y las palabras de los tópicos se comparan en
minúsculas (`tokenize` y `Topic.top_words`, en `input.py`). El pipeline de
embeddings conserva las mayúsculas y BERTopic guarda sus palabras clave en
minúsculas: comparando tal cual, "uruguay" se contaba en 6 mensajes de un run de
BERTopic cuando aparece en 72 (medido en octubre de 2026), y la coherencia y la cobertura de BERTopic daban más
bajas de lo que son.

**Palabras sueltas.** Las palabras clave de varias palabras se separan por
espacios antes de medir ("frente amplio" → "frente", "amplio"), igual que los
textos, y el top 10 cuenta las palabras ya separadas (`Topic.top_words`). Los
LLM escriben frases y los demás modelos sólo dan palabras sueltas: sin
separarlas, una frase no coincidía nunca con un token (en un run de LLM de
noviembre de 2026, el tópico de política perdía "frente amplio" y "partido
nacional"), y unirlas en un solo token mediría al LLM en otra unidad que al
resto. Cada parte lleva el peso de su frase. `keywords_dt` no cambia: la página
sigue mostrando las frases.

**El grupo de mensajes sin tópico** (`is_outlier`, el -1 de BERTopic) no es un
tema, así que no entra en el valor global de ningún método de calidad:

- `coherence_npmi`, `coherence_cv`, `assignment_coverage` y `topic_diversity`
  lo miden igual y lo dejan en `per_topic`, para poder ver cuánto cambia un
  promedio con él y sin él (la página de Tópicos tiene un checkbox para eso),
  y lo listan en `detail.outliers`. En la cobertura tampoco compite como "otro
  tópico" de `better_elsewhere`.
- `topic_similarity` y `coherence_npmi_weighted` lo saltean, igual que a los
  tópicos sin pesos, y los listan en `detail.skipped`. Si el run no tiene
  ningún tópico con pesos (los guardados antes de `keywords_dt`), la
  evaluación cierra en ERROR con ese motivo.
- `source_flow` lo cuenta como uno más: ahí importa cuántos mensajes quedaron
  sin tópico.

**Recalcular.** Cada método se aplica una vez por run. Cuando cambia el
criterio de un método sube `RESULTS_VERSION` (`manager.py`) y lo ya guardado
queda con la versión vieja: se recalcula desde la pestaña Calidad de la página
de Tópicos, o con `POST /runs/{id_r}/evaluations` y `"force": true`. La versión
2 es la de las minúsculas y el grupo sin tópico fuera del global; la 3, la de
las frases separadas en palabras sueltas y la concentración ajustada (`lift_normalized`); la 4, la de los
outliers sin palabras, los tópicos sin palabras o con base 0 dentro del global
de la cobertura y `messages_outlier` en el global. Para recalcular todos los
runs de una vez está `orchestrators/processing/recalcular_evaluaciones.py`.

Dependencias propias en `requirements.txt` (hoy, gensim), que instala el
Dockerfile de [`orchestrators/processing`](../../orchestrators/processing/README.md).

## Ubicación de los tópicos

`topic_embedding_*` guarda en `per_topic` un vector por tópico: el promedio de
los embeddings de sus top 10 palabras, ponderado por el peso de cada una y
normalizado. Como todos los modelos guardan palabras con pesos, deja a los
tópicos de BTM, BERTopic, el ETM, LDA, GSDMM y BDP en el mismo espacio. El
espacio propio de cada modelo no sirve para eso: BERTopic promedia embeddings de
mensajes y el resto usa el vocabulario de cada run.

| `name_em` | Modelo | Dimensiones |
|---|---|---|
| `topic_embedding_minilm` | `sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2`, el de BERTopic | 384 |
| `topic_embedding_mpnet` | `sentence-transformers/paraphrase-multilingual-mpnet-base-v2`: más lento, en general separa mejor | 768 |

Es una variante por modelo (ver [Variantes](#agregar-un-método)), así que los
vectores de los dos conviven en un run. Sumar otro modelo es otro decorador en
`methods/topic_embedding.py` y su fila en el catálogo.

- **No hay valor global:** `global` dice el modelo, las dimensiones y cuántos
  tópicos se ubicaron. Las páginas no la muestran como métrica: Tópicos la saca
  de su panel de evaluaciones, y la página de comparación la calcula y la
  dibuja en su pestaña Mapa.
- **El modelo** se carga con `SentenceTransformerEncoder` de
  `lib/nlp_processor` (sentence-transformers ya está en la imagen por BERTopic),
  una vez por proceso. La primera vez que se usa, el orquestador lo baja a la
  caché de HuggingFace (`/cache/huggingface`, en el volumen `modelos_cache`);
  con `HF_HUB_OFFLINE=1` tiene que estar ahí antes.
- **Pesa:** con 768 dimensiones y 200 tópicos el resultado pasa 1 MB, y viaja en
  la ficha del run. Cada componente se guarda con 4 decimales.
- **Las palabras se embeben sueltas,** sin contexto: «banco» es el mismo vector
  en un tópico de finanzas y en uno de plazas.
- Saltea el grupo sin tópico y los tópicos sin palabras (`detail.skipped`).

## Agregar un método

1. Un archivo en `methods/` con una función `(data: EvaluationInput, params: dict) -> dict`
   decorada con `@method("clave", requires={...}, params={...})`.
2. Su import al final de `methods/__init__.py`.
3. Su fila en `evaluation_method`, con `name_em` igual a la clave.

Lo que devuelve el método es `{"global": {...}, "per_topic": {...}, "detail": {...}}`
(los dos últimos, opcionales). Versión, fecha y parámetros los agrega el gestor.

**Variantes.** `evaluation_method` no tiene columna de parámetros, así que una
variante (otro `top_n`, otro juez) es otra clave con sus parámetros fijos en el
código. Se pueden apilar decoradores sobre la misma función.

## Forma de `results_ev`

```json
{
  "version": 4,
  "method": "topic_diversity",
  "params": {"top_n": 10},
  "date": "2026-09-25T14:30:00-03:00",
  "global": {"value": 0.41, "unique_words": 82, "total_words": 200, "topics": 20},
  "per_topic": {"541": {"exclusive_words": 3, "shared_words": ["gente", "años"]}},
  "detail": {"most_shared": [{"word": "gente", "topics": 15}]}
}
```

Si la evaluación falla, en lugar de `global`/`per_topic`/`detail` va `error`
con el motivo.

## Qué recibe un método de cada tópico

`EvaluationInput.topics` es `{id_dt: Topic}`. `build_topic` arma cada `Topic` a
partir de su fila de `dynamic_topics`:

| Campo | De dónde sale |
|---|---|
| `name` | `name_dt`, tal cual. |
| `words` | Las palabras de `keywords_dt`, de mayor a menor peso, tal como las dio el modelo: pueden ser frases ("frente amplio"). |
| `weights` | Los pesos de `keywords_dt`, en paralelo a `words`. Vacío si no hay. |
| `is_outlier` | `is_outlier_dt`: el grupo de mensajes sin tópico (el -1 de BERTopic). |

`topic.top_words(n)` devuelve las top-N palabras sueltas, en minúsculas y sin
repetir, y `topic.top_weights(n)`, `{palabra: peso}` con esas mismas palabras.
Los métodos usan estas dos y no `words` directo, para comparar siempre en
minúsculas y en palabras sueltas.

**Los pesos no son siempre probabilidades.** Es lo que da cada modelo: P(w|z)
en BTM y en el ETM, c-TF-IDF en BERTopic. No suman 1 y sólo están los de las
palabras guardadas (las top 10), no la distribución entera. Un método que los use
tiene que normalizar dentro de cada tópico y no comparar el valor crudo entre
modelos.

Los tópicos guardados antes de que existiera `keywords_dt` la tienen en NULL:
sus palabras siguen saliendo de `name_dt` (concatenadas con `", "` y cortadas a
100 caracteres; las separa `parse_topic_name`, que descarta la última si vino
cortada) y quedan sin pesos.

Las palabras no se sacan de `name_dt` cuando hay `keywords_dt` porque `name_dt`
puede ser un nombre legible y no la lista de palabras: el tópico -1 de BERTopic
se llama "Sin tópico". Por lo mismo, un `keywords_dt` vacío (`[]`, no NULL)
deja al tópico sin palabras: es uno al que el modelo no le dio ninguna, como
los que un LLM sólo nombra ("Gastronomía"). Las coherencias lo saltean y la
similitud lo cuenta sin pesos. La cobertura sí lo cuenta, como un tema con
cobertura 0: sus mensajes entran en la base, el techo y el global, con concentración 1
y ajustada 0, igual que los de un tópico cuyas palabras no aparecen en
ningún mensaje. El grupo sin tópico, que ETM, LDA y GSDMM guardan sin palabras, se
reconoce por `is_outlier`: sus mensajes van a `global.messages_outlier` y cuentan en
la base, como los de BERTopic.

## Compartir un run

Cada uno evalúa en su base, y lo que se le pasa a otro es la **ficha** del run:
un JSON con qué se hizo y qué dieron sus evaluaciones. No viajan mensajes,
asignaciones ni el modelo entrenado.

| Para | Endpoint |
|---|---|
| Exportar | `GET /runs/{id_r}/exportar/ficha` → `run_<id_r>_ficha.json` |
| Importar | `POST /runs-importados`, con el archivo |
| Ver lo importado | `GET /runs-importados` y `GET /runs-importados/{id_ir}/evaluations` |
| Borrar un importado | `DELETE /runs-importados/{id_ir}` |

Qué lleva la ficha (las claves son los nombres de las columnas de origen):

| Clave | Contenido |
|---|---|
| `author` | El autor del run; si no tiene, el `USUARIO` del `.env` de quien exporta. |
| `run`, `snapshot`, `pipeline` | Los datos del run, su corte del corpus y los pasos de preprocesamiento en orden, con sus parámetros. |
| `sources` | Las fuentes del run si filtra por foro (`params_r.foros`): por cada red, `name_sm`, los nombres de los foros que entraron (`forums`) y cuántos tiene (`total`). `null` si entraron todos. |
| `model`, `model_instance` | El modelo y la instancia, con sus parámetros. |
| `training_run` | Si el run es de inferencia: `run`, `sources`, `snapshot` y `pipeline` del que entrenó la instancia. |
| `topics` | Los tópicos del run, con su `id_dt` de origen. |
| `evaluations` | `name_em` y `results_ev` de las terminadas, sin tocar. |
| `skipped_evaluations` | Las que no entraron por no estar terminadas. |

Los tópicos viajan porque los resultados los nombran por `id_dt`, y esos ids
sólo existen en la base de origen: quien lee la ficha los resuelve contra su
propia lista `topics`. Por lo mismo `sources` lleva nombres: los `id_f` de
`params_r.foros` tampoco son los de quien importa.

Lo importado se guarda en `imported_run`, que no tiene claves foráneas: no hace
falta tener el pipeline, la instancia ni los mensajes del original. Al importar:

- **Los métodos tienen que estar en el catálogo de quien importa**, emparejados
  por `name_em` (los `id_em` pueden no coincidir). Si falta alguno, la ficha se
  rechaza entera y el mensaje dice cuáles dar de alta.
- **Reimportar pisa.** La identidad es autor, `id_r` de origen y fecha del run.
- **La ficha de un run propio se rechaza**: ya está en la base.
- **El snapshot se compara por nombre y cantidad de mensajes** y sólo avisa. Sin
  el mismo corpus, las métricas no son comparables con las propias.

Mismo `name_em` no garantiza mismo cálculo: si el método cambió entre una rama y
otra, los números no se comparan. Lo que viaja para notarlo son `params` y
`version` de cada resultado.

## Alta en el catálogo

```sql
INSERT INTO evaluation_method (name_em, desc_em) VALUES
  ('source_flow', 'Mensajes por red y foro en cada tópico, y su reparto entre redes. Alimenta el Sankey.'),
  ('topic_diversity', 'Proporción de palabras únicas entre las top 10 de todos los tópicos.');

INSERT INTO evaluation_method (name_em, desc_em) VALUES
  ('coherence_npmi', 'Coherencia NPMI de las top 10 palabras de cada tópico sobre los textos del run. De -1 a 1.'),
  ('coherence_cv', 'Coherencia C_V de las top 10 palabras de cada tópico sobre los textos del run. De 0 a 1.'),
  ('assignment_coverage', 'Cobertura de los mensajes por las palabras de su tópico, contra una asignación al azar (concentración).');

INSERT INTO evaluation_method (name_em, desc_em) VALUES
  ('topic_similarity', 'Similitud coseno entre los pesos de las top 10 palabras de cada par de tópicos. De 0 a 1; baja = no se pisan.'),
  ('coherence_npmi_weighted', 'Coherencia NPMI con cada par de palabras ponderado por su peso en el tópico. De -1 a 1.');

INSERT INTO evaluation_method (name_em, desc_em) VALUES
  ('topic_embedding_minilm', 'Ubicación de cada tópico en el espacio de embeddings de paraphrase-multilingual-MiniLM-L12-v2: el promedio de sus top 10 palabras, ponderado por su peso. Para el mapa de tópicos.'),
  ('topic_embedding_mpnet', 'Ubicación de cada tópico en el espacio de embeddings de paraphrase-multilingual-mpnet-base-v2: el promedio de sus top 10 palabras, ponderado por su peso. Para el mapa de tópicos.');
```
