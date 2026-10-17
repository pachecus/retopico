# nlp_processor

[← Volver al índice](../../../README.md#mapa-de-la-documentación)

Librería matemática pura encargada de la implementación de los modelos de generación de tópicos (por ejemplo, BTM, BERTopic, LDA) bajo la interfaz unificada `BaseTopicModel`.

## Diseño y Desacoplamiento

- Esta librería **NO** interactúa directamente con la base de datos (MariaDB) ni con SQLAlchemy.
- Opera exclusivamente con estructuras de datos en memoria (listas, arrays de NumPy, DataFrames, diccionarios).
- La extracción de datos desde la BD, el filtrado (por ejemplo, mediante un snapshot de mensajes y fechas) y la persistencia de los resultados generados por el modelo son responsabilidad del orquestador ([`backend/orchestrators/processing/`](../../orchestrators/processing/README.md)).

## Arquitectura

El paquete exporta principalmente:

- **`BaseTopicModel`**: Clase abstracta que define la interfaz que deben cumplir todos los modelos.
- **`BTMModel`**: Implementación de Biterm Topic Model optimizada para textos cortos.
- **`BERTopicModel`**: BERTopic sobre embeddings precalculados (ver más abajo).
- **`ETMModel`**: Embedded Topic Model, con PyTorch (ver más abajo).
- **`obtener_clase`**: Función para instanciar dinámicamente un modelo dado su nombre registrado.
- **`MODELOS`**: Diccionario de registro de clases de modelos disponibles.
- **`ejecutar_modelo`**: Entrena o carga un modelo, lo aplica a unos textos y devuelve tópicos y asignaciones en memoria, sin saber de dónde salen los textos ni adónde va el resultado. Lo comparten el orquestador con base de datos y el ejecutor del cluster.
- **`separar_config`**: Divide `params_mi` en hiperparámetros del algoritmo y configuración de ejecución (`unidad`, `derivar_hilos`, `embeddings`).
- **`Asignaciones`** y **`normalizar_asignaciones`**: Un tópico por documento con su score, y la conversión desde lo que devuelve `transform()` (una matriz o un `Asignaciones`).

*(Nota: Todo lo relacionado a los pipelines de limpieza de texto está en su propia librería y documentado en [`backend/lib/preprocessing/README.md`](../preprocessing/README.md))*.

## Embeddings

`embeddings/` calcula embeddings de documentos con un modelo de HuggingFace y los deja en archivos `.npy`. **No son parte del preprocesamiento ni se guardan en la base**: son un artefacto de la ejecución de un modelo (BERTopic los necesita como entrada), asociado al modelo de embeddings que los generó y al texto que se embebió.

```python
from lib.nlp_processor import SentenceTransformerEncoder, generar_embeddings, cargar_embeddings

encoder = SentenceTransformerEncoder("sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2", hilos=8)
emb = generar_embeddings(textos, ids, "embeddings/run_12", encoder)
emb.ids, emb.emb   # (n,) int64 y (n, dim) float32, este último mapeado a disco
```

El directorio queda con `ids.npy`, `emb.npy`, `meta.json` (modelo, dimensión, versiones, host, tiempo) y, mientras dura el cálculo, `progress.json`.

- **Se retoma.** Los vectores se escriben por chunks y el progreso avanza recién después de vaciar cada chunk a disco. Si el proceso se corta (un nodo `besteffort` puede ser desalojado), al relanzar con los mismos textos, ids y modelo sigue desde donde quedó, rehaciendo como mucho un chunk.
- **Se reutiliza.** Un directorio con el cálculo completo del mismo modelo y los mismos ids se devuelve sin recalcular. Si algo no coincide (otro modelo, otros ids) se niega antes que mezclar vectores de dos cálculos, salvo `sobrescribir=True`. Una versión distinta de una librería no invalida el cálculo. Para reutilizar no hace falta cargar el modelo de embeddings: `SentenceTransformerEncoder` lo carga recién al calcular, así que un reintento con los embeddings ya hechos no paga esa carga (en un HDD con el caché frío, son minutos).
- **Se alinea por id, no por posición**, porque los `id_m` de la base tienen huecos. `embeddings_para_ids(emb, ids)` devuelve los vectores de un subconjunto en el orden pedido, para reutilizar un cálculo en un run que usa solo una parte del corpus.
- **Solo HuggingFace.** Cualquier modelo del Hub sirve (`sentence-transformers` envuelve un modelo común agregándole un pooling); el modelo es un parámetro, no algo fijo.
- **En el cluster**, `hilos` tiene que coincidir con `--cpus-per-task`, y `HF_HOME` apuntar a un caché en el HOME. Después de la primera descarga se puede correr con `HF_HUB_OFFLINE=1`.
- El log registra el nodo y los mensajes por segundo (`embeddings_inicio`, `embeddings_progreso`, `embeddings_completos`), para notar enseguida si un job cayó en un nodo lento.

Dependencias en `requirements-bertopic.txt`, separadas de las de BTM.

## BERTopic

`BERTopicModel` agrupa mensajes por cercanía semántica: UMAP reduce los embeddings, HDBSCAN agrupa y c-TF-IDF elige las palabras clave de cada grupo. Lo que HDBSCAN no ubica queda en el tópico **-1**, que se guarda como "Sin tópico" con la marca `is_outlier_dt` (solo informativa).

- **Los embeddings no los calcula el modelo.** La clase declara `REQUIERE_EMBEDDINGS` y `ejecutar_modelo` los calcula con el modelo de HuggingFace de la clave `embeddings` de la instancia, sobre el texto del pipeline del run, y se los pasa a `fit`/`transform`. Se guardan en `MODELOS_DIR/embeddings/run_{id_r}/`.
- **El score no es una distribución.** En un run de entrenamiento es la fuerza de pertenencia al grupo que da HDBSCAN (0 para los outliers). No se compara con el P(z|d) de BTM.
- **Se guarda con safetensors en un directorio** (`modelo_{id_mi}/`), no con pickle: pesa kilobytes y no exige el mismo entorno para cargarlo. A cambio no guarda UMAP ni HDBSCAN, así que un run de **inferencia** asigna mensajes nuevos por similitud con cada tópico: ese score es una similitud coseno, distinta de la del entrenamiento, y el log lo avisa (`bertopic_score_es_similitud`).
- **Las stopwords solo afectan a las palabras clave**, no al texto que se embebe (ver abajo). Salen de `lib/preprocessing/hardware/`, el mismo directorio que usa `delete_stopwords`, que no se versiona: cada entorno tiene que tener el archivo.
- **Por defecto entrena sin textos repetidos** (`sin_duplicados`, se apaga desde la instancia). Un mismo texto publicado muchas veces (pegado en varios hilos, un bot) forma un grupo tan denso que HDBSCAN lo separa como un tópico y deja todo lo demás en una sola masa: en un día de 3118 mensajes, 18 copias de la misma pregunta dejaban 2 tópicos, y sin ellas salieron 28 (medido en octubre de 2026). `fit` entrena con un ejemplar de cada texto (sin distinguir mayúsculas ni espacios de más) y le da a cada copia el tópico y el score de su ejemplar, así todos los mensajes quedan asignados. El log lo avisa con `bertopic_duplicados`.
- **`cluster_selection_method` va en `eom`** salvo para experimentar: con los duplicados fuera, `leaf` da una cantidad de tópicos parecida pero deja más mensajes sin tópico.
- **`min_df` cuenta tópicos, no mensajes.** BERTopic junta los mensajes de cada tópico en un solo documento antes de elegir las palabras clave, así que el `min_df` del vectorizador es en cuántos tópicos tiene que aparecer una palabra. Va en 1: más alto saca justo las palabras que distinguen a cada tópico, y si salen menos tópicos que el valor, la corrida falla con un error de scikit-learn (`max_df corresponds to < documents than min_df`).
- **`0` y `""` valen como "no usar"** en `min_samples`, `nr_topics` y `stopwords_archivo`, porque el formulario de instancias del frontend nunca manda `null`.
- **Todo lo que falla por configuración falla al arrancar**, antes de calcular los embeddings.

### Las stopwords van en la instancia, no en el pipeline

BERTopic usa el texto del pipeline para dos cosas que necesitan lo contrario:

- **Los embeddings necesitan la oración completa.** El modelo de sentence-transformers aprendió con frases naturales y entiende peor un texto al que le faltan las palabras chicas. Además, algunas stopwords cambian el tema: "gente sin casa" habla de personas en situación de calle, y sin el "sin" queda "gente casa", que puede ser cualquier cosa sobre viviendas; "fuera de juego" es fútbol, y sin "fuera de" queda solo "juego".
- **Las palabras clave necesitan que no estén.** c-TF-IDF elige las palabras que más pesan en cada grupo, y sin filtro elige "que, de, la, el" para casi todos los tópicos.

Por eso el pipeline de BERTopic (el de embeddings, en el README de `lib/preprocessing`) deja las stopwords en el texto, y la instancia las saca con `stopwords_archivo` (`spanish.txt` es el default del catálogo; la clase, sin el parámetro, no saca ninguna) solo al elegir las palabras clave. Es el `stop_words` del vectorizador de BERTopic: no cambia el texto guardado ni los embeddings.

BTM es distinto: cuenta palabras sin leer oraciones, así que ahí las stopwords se sacan en el pipeline (el de bolsa de palabras).

## ETM

`ETMModel` es el Embedded Topic Model: palabras y tópicos comparten un espacio de embeddings, y un encoder infiere de la bolsa de palabras de cada mensaje sus proporciones de tópicos (θ). El porqué y lo que se tomó de la implementación de referencia están en el [README de `models`](models/README.md#4-embedded-topic-model-etm); acá, lo que importa para correrlo.

- **Va con el pipeline de bolsa de palabras** (el 1, en el README de `lib/preprocessing`), como BTM: cuenta palabras y no lee oraciones. Igual corre sobre cualquier texto: el vocabulario sale de separar el texto por espacios.
- **El score es θ del tópico asignado**, la proporción P(z|d): mismo significado que en BTM. Los pesos de las palabras de cada tópico son β, P(w|z).
- **Los mensajes sin ninguna palabra del vocabulario quedan en el tópico -1** ("Sin tópico", score 0), que se guarda con la marca `is_outlier_dt`. Son los que el pipeline dejó vacíos o con palabras que no pasaron `min_df`/`max_df`. El log lo avisa con `etm_docs_sin_vocabulario`.
- **Los embeddings de palabras (ρ) salen de tres lugares**, según `embeddings_palabras`:
  - `aprendidos`: se entrenan junto con el modelo. Es el ETM base del paper.
  - `skipgram`: antes del ETM, un word2vec skip-gram sobre los mismos textos (`skipgram_ventana`, `skipgram_epocas`, `skipgram_negativos`, `skipgram_hilos`).
  - `archivo`: vectores pre-entrenados sobre un corpus grande, leídos de `vectores_archivo` (abajo).

  Con `skipgram` y `archivo`, `entrenar_embeddings` en falso deja ρ fijo, como en el paper con embeddings pre-entrenados; en verdadero, arranca de ahí y se sigue ajustando.

  No usa los embeddings por documento de `embeddings/`: no declara `REQUIERE_EMBEDDINGS`, y su parámetro no se llama `embeddings` porque esa clave la saca `separar_config`.
- **El skip-gram corre en un hilo por defecto**, que es lo que hace que la misma semilla dé los mismos vectores. `skipgram_hilos` lo acelera, pero con más de uno gensim reparte el trabajo en un orden que no se repite y dos corridas iguales dan vectores distintos. Usa todas las palabras del texto como contexto, también las que no entraron al vocabulario. La ρ final se guarda con el modelo, así que un run de inferencia no necesita gensim.
- **`skipgram_epocas` va en 50 y `entrenar_embeddings` en falso.** En 20 Newsgroups, con 100 épocas de ETM, NPMI × diversidad da 0,074 con `aprendidos`, 0,099 con el skip-gram fijo de 50 épocas, 0,084 con ese mismo skip-gram ajustable y 0,079 con uno fijo de 5 épocas (medido en octubre de 2026). Ese skip-gram en un hilo tardó 23 minutos sobre 18.000 documentos, cuatro veces lo que tardó el ETM; con 6 hilos tardó 6 minutos y la calidad no bajó (0,104, en una sola corrida). En un corpus grande conviene subir `skipgram_hilos` y aceptar que no sea reproducible.
- **Se guarda con safetensors en un directorio** (`modelo_{id_mi}/`, con `pesos.safetensors` y `uy_meta.json`). Un run de inferencia carga los pesos y el vocabulario y da el mismo θ que el entrenamiento para los mismos textos; en mensajes nuevos, las palabras fuera del vocabulario se ignoran.
- **`epochs` va en 100 por defecto**, y no en las 20 de la referencia. En 20 Newsgroups, coherencia NPMI por diversidad de tópicos da 0,015 con 20 épocas (los tópicos se pisan), 0,074 con 100 y 0,082 con 200, que tarda el doble (medido en octubre de 2026). En otro corpus el punto puede ser otro: el grid search sirve para buscarlo.
- **El tiempo crece con el corpus, el vocabulario y las épocas.** En CPU con 6 hilos, una época sobre 100.000 mensajes con 20.000 palabras de vocabulario tarda alrededor de un minuto (medido en octubre de 2026), así que las 100 épocas por defecto son unas dos horas. `max_vocab` es lo que más lo baja: la primera capa del encoder y β tienen una fila por palabra. El log registra cada época (`etm_epoca`, con la pérdida) y el frontend muestra cuánto falta.
- **Si la pérdida deja de ser un número, el run falla** con un error que lo dice: suele ser un `lr` demasiado alto.
- **`0` en `max_vocab` es "sin tope"**, porque el formulario de instancias del frontend nunca manda `null`.

### Vectores pre-entrenados (`embeddings_palabras: archivo`)

- **Van en `lib/nlp_processor/vectores/`**, que no se versiona (hay que crearlo): cada entorno baja los suyos, como las stopwords de `lib/preprocessing/hardware/`. `vectores_archivo` es el nombre del archivo, no una ruta. En la PC alcanza con dejarlo en `backend/lib/nlp_processor/vectores/`: el orquestador monta `backend/lib`, así que lo ve sin reconstruir la imagen. Para el cluster, ver su [README](../../orchestrators/cluster/README.md#lo-que-tiene-que-estar-en-el-cluster).
- **Formato texto de word2vec/fastText**, `.vec` o `.vec.gz`: una palabra y sus números por línea, con o sin la primera línea "palabras dimensión". El binario (`.bin`) no. En español, los de fastText entrenados con Common Crawl y Wikipedia: `cc.es.300.vec.gz` (1,3 GB, 2 millones de palabras), de [fasttext.cc](https://fasttext.cc/docs/en/crawl-vectors.html).
- **Se lee en streaming** y solo se guardan los vectores de las palabras del vocabulario. Una palabra toma el vector de su forma exacta en el archivo y, si no está, el de la forma que pasada a minúsculas coincide (el pipeline pasa todo a minúsculas y fastText distingue mayúsculas).
- **Las palabras que no están en el archivo** (jerga, lemas, las etiquetas del pipeline como `etq_num`) se resuelven con `vectores_faltantes`: `aprender` (el default) les da un vector al azar que se entrena, aunque las demás queden fijas; `descartar` las saca del vocabulario. El log dice cuántas faltaron, qué proporción y veinte de ejemplo (`etm_vectores_listos`).
- **`rho_size` es la dimensión del archivo**, sea cual sea el de la instancia. Si no coinciden, el log lo avisa (`etm_vectores_dimension`).
- **No da mejores tópicos por sí solo.** En 20 Newsgroups, con los vectores de fastText en inglés (`cc.en.300.vec.gz`) y 100 épocas de ETM, NPMI × diversidad da 0,060 con ρ fijo y 0,070 ajustable, por debajo de `aprendidos` (0,074) y del skip-gram fijo (0,099); leer el archivo sumó unos 4 minutos a cada entrenamiento (medido en octubre de 2026). Los vectores de la web general no conocen el uso de las palabras en el corpus, que el skip-gram sí aprende de él. En otro corpus puede ser distinto: vale la pena probarlo en el grid search antes que darlo por bueno.
- **El archivo solo hace falta para entrenar.** ρ se guarda con el modelo: un run de inferencia no lo lee, y puede correr en un entorno que no lo tiene. Si falta al entrenar, el run falla al arrancar, con la lista de los que hay.

Dependencias: torch, scipy, gensim (solo para `skipgram`) y safetensors, de `requirements-bertopic.txt` (safetensors llega con transformers). Sin ellas el paquete importa igual, pero el ETM no corre. gensim va en la misma versión que fija `lib/evaluation`: el orquestador instala los dos archivos.

## Registro de Modelos

Se deja una serie de inserts para agregar los modelos base a la BD:

- **BTM** (Biterm Topic Model).
- **BERTopic**, más abajo.
- **ETM** (Embedded Topic Model), al final.

```sql
INSERT INTO model (name_mdl, params_mdl, desc_mdl, trainable_mdl)
VALUES (
    'BTM',
    '{"type": "object", "properties": {"num_topics": {"type": ["integer"], "title": "Cantidad de Tópicos (K)", "description": "Número de tópicos a extraer del corpus.", "default": 20, "minimum": 1, "nullable": false}, "alpha": {"type": ["number", "null"], "title": "Alpha (Prior de Tópicos)", "description": "Hiperparámetro de Dirichlet para la distribución tópico-documento.", "minimum": 0.0, "nullable": true}, "beta": {"type": ["number"], "title": "Beta (Prior de Palabras)", "description": "Hiperparámetro de Dirichlet para la distribución palabra-tópico.", "default": 0.01, "minimum": 0.0, "nullable": false}, "iterations": {"type": ["integer"], "title": "Iteraciones del Muestreo (Gibbs)", "description": "Número de iteraciones de Gibbs Sampling.", "default": 1000, "minimum": 1, "nullable": false}, "top_words_m": {"type": ["integer"], "title": "Top Words (M)", "description": "Número de palabras top por tópico para cálculos internos de bitermplus.", "default": 20, "minimum": 1, "nullable": false}, "seed": {"type": ["integer"], "title": "Semilla Random", "description": "Semilla aleatoria para reproducibilidad.", "default": 42, "nullable": false}}, "required": ["num_topics", "beta", "iterations", "top_words_m"]}',
    'Biterm Topic Model - Optimizado para inferencia en textos cortos',
    1
);
```

```sql
INSERT INTO model (name_mdl, params_mdl, desc_mdl, trainable_mdl)
VALUES (
    'BERTopic',
    '{"type": "object", "properties": {"embeddings": {"type": ["string"], "title": "Modelo de embeddings", "description": "Nombre de un modelo de HuggingFace (sentence-transformers). Se calcula sobre el texto del pipeline del run.", "default": "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2", "nullable": false}, "min_cluster_size": {"type": ["integer"], "title": "Tamaño mínimo de tópico", "description": "Mínimo de documentos para formar un tópico (HDBSCAN). Es lo que más pesa en cuántos tópicos salen.", "default": 15, "minimum": 2, "nullable": false}, "min_samples": {"type": ["integer"], "title": "min_samples (HDBSCAN)", "description": "Más alto, más documentos quedan sin tópico. 0 usa el tamaño mínimo de tópico.", "default": 0, "minimum": 0, "nullable": false}, "n_neighbors": {"type": ["integer"], "title": "Vecinos (UMAP)", "description": "Más alto da tópicos más generales.", "default": 15, "minimum": 2, "nullable": false}, "n_components": {"type": ["integer"], "title": "Dimensiones (UMAP)", "description": "Dimensiones a las que se reducen los embeddings antes de agrupar.", "default": 5, "minimum": 1, "nullable": false}, "nr_topics": {"type": ["integer"], "title": "Reducir a N tópicos", "description": "Fusiona tópicos hasta dejar esta cantidad. 0 no reduce.", "default": 0, "minimum": 0, "nullable": false}, "top_n_words": {"type": ["integer"], "title": "Palabras por tópico", "description": "Palabras clave que describen cada tópico.", "default": 10, "minimum": 1, "nullable": false}, "min_df": {"type": ["integer"], "title": "Mínimo de tópicos por palabra clave", "description": "En cuántos tópicos tiene que aparecer una palabra para ser palabra clave. Dejar en 1: más alto saca las palabras propias de cada tópico, y falla si salen menos tópicos que este valor.", "default": 1, "minimum": 1, "nullable": false}, "stopwords_archivo": {"type": ["string"], "title": "Stopwords de las palabras clave", "description": "Archivo en lib/preprocessing/hardware (ej. spanish.txt). Solo afecta las palabras clave, no el texto embebido. Vacío: ninguna.", "default": "spanish.txt", "nullable": false}, "seed": {"type": ["integer"], "title": "Semilla", "description": "Semilla de UMAP, para reproducibilidad.", "default": 42, "nullable": false}, "cluster_selection_method": {"type": ["string"], "title": "Selección de tópicos (HDBSCAN)", "description": "eom (recomendado): se queda con los grupos más estables. leaf: más tópicos y más chicos, pero más mensajes sin tópico.", "default": "eom", "enum": ["eom", "leaf"], "nullable": false}, "sin_duplicados": {"type": ["boolean"], "title": "Entrenar sin mensajes repetidos", "description": "Agrupa con un ejemplar de cada texto repetido y le da a cada copia el tópico de su ejemplar. Evita que un texto pegado muchas veces deforme los tópicos.", "default": true, "nullable": false}, "derivar_hilos": {"type": ["boolean"], "title": "Calcular tópicos por hilo", "description": "Además de mensaje-tópico, calcula hilo-tópico a partir de los mensajes.", "default": true, "nullable": false}}, "required": ["embeddings", "min_cluster_size", "n_neighbors", "n_components", "top_n_words", "min_df", "seed"]}',
    'BERTopic - Tópicos por cercanía semántica (embeddings + UMAP + HDBSCAN)',
    1
);
```

```sql
INSERT INTO model (name_mdl, params_mdl, desc_mdl, trainable_mdl)
VALUES (
    'ETM',
    '{"type": "object", "properties": {"embeddings_palabras": {"type": ["string"], "title": "Embeddings de palabras", "description": "De dónde salen los vectores de las palabras (ρ). aprendidos: se entrenan junto con el modelo. skipgram: un word2vec skip-gram sobre los mismos textos, antes del ETM. archivo: vectores pre-entrenados de un archivo (fastText, word2vec).", "default": "aprendidos", "enum": ["aprendidos", "skipgram", "archivo"], "nullable": false}, "entrenar_embeddings": {"type": ["boolean"], "title": "Seguir ajustando los embeddings", "description": "Con skipgram o archivo: si los vectores de las palabras se siguen entrenando con el ETM o quedan fijos. Con aprendidos no se usa.", "default": false, "nullable": false}, "skipgram_ventana": {"type": ["integer"], "title": "Ventana del skip-gram", "description": "Palabras de contexto a cada lado. Solo con skipgram.", "default": 4, "minimum": 1, "nullable": false}, "skipgram_epocas": {"type": ["integer"], "title": "Épocas del skip-gram", "description": "Pasadas del skip-gram por el corpus. Solo con skipgram.", "default": 50, "minimum": 1, "nullable": false}, "skipgram_negativos": {"type": ["integer"], "title": "Muestras negativas del skip-gram", "description": "Palabras al azar que el skip-gram contrasta con cada par palabra-contexto. 10 es el de la implementación de referencia. Solo con skipgram.", "default": 10, "minimum": 1, "nullable": false}, "skipgram_hilos": {"type": ["integer"], "title": "Hilos del skip-gram", "description": "Con 1, la misma semilla da los mismos vectores. Con más va más rápido, pero deja de ser reproducible. Solo con skipgram.", "default": 1, "minimum": 1, "nullable": false}, "vectores_archivo": {"type": ["string"], "title": "Archivo de vectores", "description": "Con archivo: nombre del archivo en lib/nlp_processor/vectores (ej. cc.es.300.vec.gz), en formato texto de word2vec/fastText, .vec o .vec.gz. Vacío con las otras opciones.", "default": "", "nullable": false}, "vectores_faltantes": {"type": ["string"], "title": "Palabras que no están en el archivo", "description": "Con archivo: aprender (arrancan al azar y se entrenan, aunque las demás queden fijas) o descartar (salen del vocabulario).", "default": "aprender", "enum": ["aprender", "descartar"], "nullable": false}, "num_topics": {"type": ["integer"], "title": "Cantidad de Tópicos (K)", "description": "Número de tópicos a extraer del corpus.", "default": 20, "minimum": 1, "nullable": false}, "epochs": {"type": ["integer"], "title": "Épocas", "description": "Pasadas completas por el corpus durante el entrenamiento.", "default": 100, "minimum": 1, "nullable": false}, "batch_size": {"type": ["integer"], "title": "Tamaño del batch", "description": "Documentos por paso del optimizador.", "default": 1000, "minimum": 1, "nullable": false}, "lr": {"type": ["number"], "title": "Learning rate", "description": "Tasa de aprendizaje del optimizador. Si la pérdida deja de ser un número, bajarla.", "default": 0.005, "minimum": 1e-06, "nullable": false}, "weight_decay": {"type": ["number"], "title": "Weight decay", "description": "Regularización L2 del optimizador.", "default": 1.2e-06, "minimum": 0.0, "nullable": false}, "optimizer": {"type": ["string"], "title": "Optimizador", "description": "Algoritmo de optimización. adam es el de la implementación de referencia.", "default": "adam", "enum": ["adam", "adagrad", "adadelta", "rmsprop", "asgd", "sgd"], "nullable": false}, "t_hidden_size": {"type": ["integer"], "title": "Tamaño del encoder", "description": "Neuronas de cada una de las dos capas ocultas del encoder.", "default": 800, "minimum": 1, "nullable": false}, "theta_act": {"type": ["string"], "title": "Activación del encoder", "description": "Función de activación de las capas ocultas del encoder.", "default": "relu", "enum": ["relu", "tanh", "softplus", "rrelu", "leakyrelu", "elu", "selu"], "nullable": false}, "enc_drop": {"type": ["number"], "title": "Dropout del encoder", "description": "Proporción de dropout a la salida del encoder. 0 no aplica dropout.", "default": 0.0, "minimum": 0.0, "maximum": 0.99, "nullable": false}, "clip": {"type": ["number"], "title": "Recorte del gradiente", "description": "Norma máxima del gradiente. 0 no recorta.", "default": 0.0, "minimum": 0.0, "nullable": false}, "rho_size": {"type": ["integer"], "title": "Dimensión de los embeddings", "description": "Dimensión del espacio donde viven palabras y tópicos. Con archivo la define el archivo.", "default": 300, "minimum": 1, "nullable": false}, "min_df": {"type": ["integer"], "title": "Mínimo de documentos por palabra", "description": "Una palabra entra al vocabulario si aparece en al menos esta cantidad de documentos.", "default": 2, "minimum": 1, "nullable": false}, "max_df": {"type": ["number"], "title": "Máximo de documentos por palabra (proporción)", "description": "Se sacan del vocabulario las palabras que aparecen en más de esta proporción de los documentos.", "default": 0.7, "minimum": 0.01, "maximum": 1.0, "nullable": false}, "max_vocab": {"type": ["integer"], "title": "Tope del vocabulario", "description": "Se queda con las palabras más frecuentes hasta esta cantidad. 0 sin tope.", "default": 0, "minimum": 0, "nullable": false}, "top_n_words": {"type": ["integer"], "title": "Palabras por tópico", "description": "Palabras que describen cada tópico.", "default": 10, "minimum": 1, "nullable": false}, "seed": {"type": ["integer"], "title": "Semilla", "description": "Semilla de los pesos iniciales, el orden de los batches y el muestreo, para reproducibilidad.", "default": 42, "nullable": false}, "derivar_hilos": {"type": ["boolean"], "title": "Calcular tópicos por hilo", "description": "Además de mensaje-tópico, calcula hilo-tópico a partir de los mensajes.", "default": true, "nullable": false}}, "required": ["embeddings_palabras", "num_topics", "epochs", "batch_size", "lr", "optimizer", "t_hidden_size", "theta_act", "rho_size", "min_df", "max_df", "top_n_words", "seed"]}',
    'Embedded Topic Model - Palabras y tópicos en un mismo espacio de embeddings',
    1
);
```

`embeddings` y `derivar_hilos` no son hiperparámetros del algoritmo: los separa `separar_config` antes de construir el modelo.
