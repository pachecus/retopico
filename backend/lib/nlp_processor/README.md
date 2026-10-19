# nlp_processor

[← Volver al índice](../../../README.md#mapa-de-la-documentación)

Librería matemática pura encargada de la implementación de los modelos de generación de tópicos (por ejemplo, BTM, BERTopic, GSDMM, LDA) bajo la interfaz unificada `BaseTopicModel`.

## Diseño y Desacoplamiento

- Esta librería **NO** interactúa directamente con la base de datos (MariaDB) ni con SQLAlchemy.
- Opera exclusivamente con estructuras de datos en memoria (listas, arrays de NumPy, DataFrames, diccionarios).
- La extracción de datos desde la BD, el filtrado (por ejemplo, mediante un snapshot de mensajes y fechas) y la persistencia de los resultados generados por el modelo son responsabilidad del orquestador ([`backend/orchestrators/processing/`](../../orchestrators/processing/README.md)).

## Arquitectura

El paquete exporta principalmente:

- **`BaseTopicModel`**: Clase abstracta que define la interfaz que deben cumplir todos los modelos.
- **`BTMModel`**: Implementación de Biterm Topic Model optimizada para textos cortos.
- **`BERTopicModel`**: BERTopic sobre embeddings precalculados (ver más abajo).
- **`LDAModel`**: Implementación de Latent Dirichlet Allocation (`scikit-learn`), operando por defecto con hilos concatenados (`unidad = "hilo"`).
- **`GSDMMModel`**: GSDMM, un tópico por mensaje, implementado en numpy (ver más abajo).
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

Dependencias en `requirements-bertopic.txt`, separadas de las de BTM y LDA.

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

BTM, LDA y GSDMM son distintos: cuentan palabras sin leer oraciones, así que ahí las stopwords se sacan en el pipeline (el de bolsa de palabras), aunque `LDAModel` también permite indicar un `stopwords_archivo` opcional en el vectorizador.

## LDA

`LDAModel` implementa Latent Dirichlet Allocation (`CountVectorizer` + `LatentDirichletAllocation` de `scikit-learn`):

- **Opera por hilo por defecto (`"unidad": "hilo"` en `params_mdl`).** Para mitigar la dispersión (*sparsity*) de los mensajes cortos de redes sociales, `ejecutar_modelo` agrupa internamente los mensajes limpios (`clean_message_mv`) por `id_t` (ordenados por `id_m` ascendente), entrena e infiere sobre los hilos concatenados y luego expande el tópico y score asignado a cada hilo hacia sus mensajes (`id_m`).
- **Persistencia en `message_dt` y `thread_dt`.** Como `ejecutar_modelo` devuelve las asignaciones ya expandidas por `id_m` y fuerza `derivar_hilos = True` cuando `unidad == "hilo"`, `crud.guardar_resultado_modelo` guarda el score heredado del hilo en `message_dt` (`probability_mdt`) y calcula `thread_dt` (`probability_tdt`) promediando los mensajes del hilo (lo que reproduce exactamente el score del hilo, $\frac{N \cdot \text{score}}{N} = \text{score}$), sin que la capa de persistencia ni la API dependan de la unidad documental.
- **Documentos fuera del vocabulario (OOV).** Si un documento queda con 0 términos del vocabulario luego de vectorizar (`doc_lengths == 0`), `LDAModel.transform` le asigna el tópico `-1` (`"Sin tópico"`, `is_outlier=True`) con `score = 0.0`, evitando que la distribución prior uniforme de LDA lo asigne artificialmente al tópico `0`.

## GSDMM

`GSDMMModel` implementa GSDMM (Yin y Wang, KDD 2014), que supone que **cada mensaje tiene un solo tópico**. En textos cortos casi siempre es así, y suponerlo evita la escasez de co-ocurrencias que sufre LDA. Se muestrea con Gibbs colapsado: en cada iteración, cada mensaje se cambia al cluster con más mensajes (vía `alpha`) y con palabras más parecidas a las suyas (vía `beta`). Corre sobre el pipeline "1. Bolsa de palabras".

- **`num_topics` es una cota, no la cantidad final.** Los clusters arrancan todos con mensajes y la mayoría se vacía en las primeras iteraciones: con K = 40 sobre 94 mil mensajes quedaron 32. Solo se guardan los que terminan con mensajes, **renumerados por tamaño** (0 es el más grande). GSDMM puede vaciar clusters pero no crear nuevos, así que conviene que K sobre: con menos clusters que temas, los fuerza a juntarse. `alpha` y `beta` son los que más mueven la cantidad final.
- **El score es p(z|d)**, la probabilidad condicional del cluster asignado (ecuación 4 del paper), con el mensaje sacado de los conteos y renormalizada sobre los clusters con mensajes. En el entrenamiento, el cluster es el del último barrido de Gibbs, que no siempre es el más probable. En la inferencia es el de mayor p(z|d) con los conteos entrenados. Las palabras clave pesan φ = (n_z^w + β) / (n_z + Vβ), un P(w|z) como el de BTM.
- **Los mensajes sin palabras van al tópico -1** ("Sin tópico"), con score 0: no participan del muestreo, y en la inferencia se ignoran las palabras fuera del vocabulario. Si no, GSDMM los mandaría al cluster más grande solo por su tamaño. En la práctica es raro, porque el orquestador y el CSV del cluster ya descartan los textos vacíos: queda para los de solo espacios y para inferencias sobre mensajes sin ninguna palabra conocida.
- **`sin_duplicados` está apagado por defecto**, para que sin tocarlo sea el GSDMM del paper. Prendido, entrena con un ejemplar de cada texto repetido (sin distinguir mayúsculas ni espacios de más) y cada copia recibe el tópico y el score de su ejemplar, como en BERTopic.
- **Se guarda con pickle** (`modelo_{id_mi}.pkl`), pero solo arrays de numpy, el vocabulario y los hiperparámetros: no hay ningún objeto de una librería que exija las mismas versiones para cargarlo, a diferencia del de BTM.
- **Tiempos** (octubre de 2026): con K = 40, unos 6,3 s por iteración cada 94 mil mensajes en la PC, así que un entrenamiento de 30 iteraciones tarda unos 3 minutos. En el cluster, 45 mil mensajes tardaron 108 s en `node05`. El corpus entero (15 millones de mensajes) serían unas 8 horas: entra en un job sin acelerar nada.

### Por qué una implementación propia, y cómo se validó

La implementación de referencia en Python ([rwalk/gsdmm](https://github.com/rwalk/gsdmm)) no está en PyPI y es Python puro, y [`tweetopic`](https://pypi.org/project/tweetopic/) exige `scikit-learn<1.4`, incompatible con el de BERTopic. Así que `GSDMMModel` es propia, en numpy y sin dependencias, y se validó contra la original en Java de los autores ([jackyin12/GSDMM](https://github.com/jackyin12/GSDMM)) y contra rwalk (octubre de 2026):

- **La fórmula.** Sobre un estado real de 2.000 mensajes, la p(z|d) de 300 de ellos coincide con la de Yin con una diferencia relativa de 2e-12 (mismo argmax en los 300, incluidos los 143 con palabras repetidas), y con la de rwalk con una de 1e-13 sobre los mismos mensajes sin palabras repetidas.
- **El comportamiento.** Con 5 corridas por implementación, sobre el dataset `Tweet` de Yin (2.472 tweets con su cluster verdadero) y sobre 5.000 mensajes del corpus: misma cantidad de clusters finales, misma curva por iteración y el mismo NMI contra los clusters verdaderos (0,868 contra 0,870 de Yin). La concordancia entre una corrida nuestra y una de la referencia es igual a la que hay entre dos corridas de la misma implementación: el azar no deja que sean idénticas.
- **rwalk se aparta en dos puntos.** Implementa la ecuación 3 del paper, que supone cada palabra una vez por mensaje: con palabras repetidas da otra cosa. Y calcula `exp()` sin restar el máximo, así que en los mensajes largos su vector de probabilidad da cero y `numpy.random.multinomial` los manda siempre al último cluster: en el corpus, ese cluster juntaba de 800 a 980 mensajes de unas 50 palabras. Nuestra implementación sigue la ecuación 4 y calcula en logaritmos, como la de Yin.
- **Una corrida es unas 20 veces más rápida que la de rwalk**: 10 s contra 265 s sobre los 5.000 mensajes.

## Registro de Modelos

Se deja una serie de inserts para agregar los modelos base a la BD:

- **BTM**, **BERTopic**, **LDA** y **GSDMM**.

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
    'LDA',
    '{"type": "object", "properties": {"unidad": {"title": "Unidad de documento", "description": "Qué se toma como documento para entrenar e inferir: hilo (concatena todos los mensajes limpios del hilo) o mensaje.", "default": "hilo", "enum": ["hilo", "mensaje"], "type": ["string"], "nullable": false}, "num_topics": {"title": "Cantidad de Tópicos (K)", "description": "Número de tópicos a extraer del corpus.", "default": 20, "minimum": 1, "type": ["integer"], "nullable": false}, "alpha": {"title": "Alpha (Prior Documento-Tópico)", "exclusiveMinimum": 0.0, "description": "Prior de Dirichlet documento-tópico (doc_topic_prior). Null usa 1/K.", "minimum": 0.0, "type": ["number", "null"], "nullable": true}, "beta": {"title": "Beta (Prior Tópico-Palabra)", "exclusiveMinimum": 0.0, "description": "Prior de Dirichlet tópico-palabra (topic_word_prior). Null usa 1/K.", "minimum": 0.0, "type": ["number", "null"], "nullable": true}, "max_iter": {"title": "Iteraciones máximas (EM)", "description": "Cantidad de pasadas de Expectation-Maximization sobre el corpus.", "default": 20, "minimum": 1, "type": ["integer"], "nullable": false}, "learning_method": {"title": "Método de aprendizaje", "description": "batch: usa todo el corpus en cada iteración EM. online: actualiza por mini-batches variacionales.", "default": "batch", "enum": ["batch", "online"], "type": ["string"], "nullable": false}, "learning_decay": {"title": "Tasa de decaimiento (online)", "exclusiveMinimum": 0.5, "description": "Parámetro kappa en (0.5, 1.0] que controla la velocidad de aprendizaje en modo online.", "default": 0.7, "minimum": 0.5, "maximum": 1.0, "type": ["number"], "nullable": false}, "learning_offset": {"title": "Offset de aprendizaje (online)", "exclusiveMinimum": 0.0, "description": "Parámetro tau_0 (> 0) que atenúa las primeras iteraciones en modo online.", "default": 10.0, "minimum": 0.0, "type": ["number"], "nullable": false}, "batch_size": {"title": "Tamaño de lote (online)", "description": "Cantidad de documentos por mini-batch en modo online.", "default": 128, "minimum": 1, "type": ["integer"], "nullable": false}, "min_df": {"title": "Mínimo de documentos por palabra (min_df)", "description": "En cuántos documentos (hilos) debe aparecer un término para entrar al vocabulario.", "default": 2, "minimum": 1, "type": ["integer"], "nullable": false}, "max_df": {"title": "Proporción máxima de documentos (max_df)", "exclusiveMinimum": 0.0, "description": "Fracción máxima de documentos (0.0, 1.0] en que puede aparecer un término antes de descartarse por demasiado frecuente.", "default": 0.95, "minimum": 0.0, "maximum": 1.0, "type": ["number"], "nullable": false}, "max_features": {"title": "Tamaño máximo de vocabulario", "description": "Cantidad máxima de términos más frecuentes a conservar. Null no impone límite.", "minimum": 1, "type": ["integer", "null"], "nullable": true}, "top_n_words": {"title": "Palabras por tópico", "description": "Cantidad de palabras clave principales que describen cada tópico.", "default": 10, "minimum": 1, "type": ["integer"], "nullable": false}, "stopwords_archivo": {"title": "Stopwords adicionales", "description": "Archivo opcional en lib/preprocessing/hardware (ej. spanish.txt). Null si el pipeline ya quitó las stopwords.", "type": ["string", "null"], "nullable": true}, "seed": {"title": "Semilla Random", "description": "Semilla aleatoria para reproducibilidad. Null no fija semilla.", "default": 42, "minimum": 0, "type": ["integer", "null"], "nullable": true}}, "required": ["unidad", "num_topics", "max_iter", "learning_method", "min_df", "max_df", "top_n_words"]}',
    'Latent Dirichlet Allocation - Modelo generativo sobre hilos concatenados',
    1
);
```

```sql
INSERT INTO model (name_mdl, params_mdl, desc_mdl, trainable_mdl)
VALUES (
    'GSDMM',
    '{"type": "object", "properties": {"num_topics": {"type": ["integer"], "title": "Máximo de tópicos (K)", "description": "Cota superior: los clusters que quedan vacíos se descartan, así que salen menos. Conviene que sobre.", "default": 40, "minimum": 1, "nullable": false}, "alpha": {"type": ["number"], "title": "Alpha (prior de clusters)", "description": "Más alto, más chance de que un mensaje vaya a un cluster chico o vacío.", "default": 0.1, "minimum": 0.001, "nullable": false}, "beta": {"type": ["number"], "title": "Beta (prior de palabras)", "description": "Más bajo, clusters más homogéneos y, en general, más clusters.", "default": 0.1, "minimum": 0.001, "nullable": false}, "iterations": {"type": ["integer"], "title": "Iteraciones (Gibbs)", "description": "Barridos de Gibbs sobre todo el corpus.", "default": 30, "minimum": 1, "nullable": false}, "top_n_words": {"type": ["integer"], "title": "Palabras por tópico", "description": "Palabras clave que describen cada tópico.", "default": 10, "minimum": 1, "nullable": false}, "seed": {"type": ["integer"], "title": "Semilla", "description": "Semilla de la inicialización y del muestreo, para reproducibilidad.", "default": 42, "nullable": false}, "sin_duplicados": {"type": ["boolean"], "title": "Entrenar sin mensajes repetidos", "description": "Entrena con un ejemplar de cada texto repetido y le da a cada copia el tópico de su ejemplar.", "default": false, "nullable": false}, "derivar_hilos": {"type": ["boolean"], "title": "Calcular tópicos por hilo", "description": "Además de mensaje-tópico, calcula hilo-tópico a partir de los mensajes.", "default": true, "nullable": false}}, "required": ["num_topics", "alpha", "beta", "iterations", "top_n_words", "seed"]}',
    'GSDMM - Un tópico por documento, para textos cortos (Gibbs Sampling Dirichlet Multinomial Mixture)',
    1
);
```

`unidad`, `embeddings` y `derivar_hilos` no son hiperparámetros del algoritmo: los separa `separar_config` antes de construir el modelo.

En GSDMM, `alpha` y `beta` tienen mínimo 0.001 y no 0 porque el formulario de instancias solo entiende un mínimo inclusivo, y el modelo exige que sean mayores que 0.
