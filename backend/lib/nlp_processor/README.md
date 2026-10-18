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
- **`LDAModel`**: Implementación de Latent Dirichlet Allocation (`scikit-learn`), operando por defecto con hilos concatenados (`unidad = "hilo"`).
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

BTM y LDA son distintos: cuentan palabras sin leer oraciones, así que ahí las stopwords se sacan en el pipeline (el de bolsa de palabras), aunque `LDAModel` también permite indicar un `stopwords_archivo` opcional en el vectorizador.

## LDA

`LDAModel` implementa Latent Dirichlet Allocation (`CountVectorizer` + `LatentDirichletAllocation` de `scikit-learn`):

- **Opera por hilo por defecto (`"unidad": "hilo"` en `params_mdl`).** Para mitigar la dispersión (*sparsity*) de los mensajes cortos de redes sociales, `ejecutar_modelo` agrupa internamente los mensajes limpios (`clean_message_mv`) por `id_t` (ordenados por `id_m` ascendente), entrena e infiere sobre los hilos concatenados y luego expande el tópico y score asignado a cada hilo hacia sus mensajes (`id_m`).
- **Persistencia en `message_dt` y `thread_dt`.** Como `ejecutar_modelo` devuelve las asignaciones ya expandidas por `id_m` y fuerza `derivar_hilos = True` cuando `unidad == "hilo"`, `crud.guardar_resultado_modelo` guarda el score heredado del hilo en `message_dt` (`probability_mdt`) y calcula `thread_dt` (`probability_tdt`) promediando los mensajes del hilo (lo que reproduce exactamente el score del hilo, $\frac{N \cdot \text{score}}{N} = \text{score}$), sin que la capa de persistencia ni la API dependan de la unidad documental.
- **Documentos fuera del vocabulario (OOV).** Si un documento queda con 0 términos del vocabulario luego de vectorizar (`doc_lengths == 0`), `LDAModel.transform` le asigna el tópico `-1` (`"Sin tópico"`, `is_outlier=True`) con `score = 0.0`, evitando que la distribución prior uniforme de LDA lo asigne artificialmente al tópico `0`.

## Registro de Modelos

Se deja una serie de inserts para agregar los modelos base a la BD:

- **BTM**, **BERTopic** y **LDA**.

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
    '{
      "type": "object",
      "properties": {
        "unidad": {
          "type": ["string"],
          "title": "Unidad de documento",
          "description": "Qué se toma como documento para entrenar e inferir: hilo (concatena todos los mensajes limpios del hilo) o mensaje.",
          "default": "hilo",
          "enum": ["hilo", "mensaje"],
          "nullable": false
        },
        "num_topics": {
          "type": ["integer"],
          "title": "Cantidad de Tópicos (K)",
          "description": "Número de tópicos a extraer del corpus.",
          "default": 20,
          "minimum": 1,
          "nullable": false
        },
        "alpha": {
          "type": ["number", "null"],
          "title": "Alpha (Prior Documento-Tópico)",
          "description": "Prior de Dirichlet documento-tópico (doc_topic_prior). Null usa 1/K.",
          "default": null,
          "exclusiveMinimum": 0.0,
          "nullable": true
        },
        "beta": {
          "type": ["number", "null"],
          "title": "Beta (Prior Tópico-Palabra)",
          "description": "Prior de Dirichlet tópico-palabra (topic_word_prior). Null usa 1/K.",
          "default": null,
          "exclusiveMinimum": 0.0,
          "nullable": true
        },
        "max_iter": {
          "type": ["integer"],
          "title": "Iteraciones máximas (EM)",
          "description": "Cantidad de pasadas de Expectation-Maximization sobre el corpus.",
          "default": 20,
          "minimum": 1,
          "nullable": false
        },
        "learning_method": {
          "type": ["string"],
          "title": "Método de aprendizaje",
          "description": "batch: usa todo el corpus en cada iteración EM. online: actualiza por mini-batches variacionales.",
          "default": "batch",
          "enum": ["batch", "online"],
          "nullable": false
        },
        "learning_decay": {
          "type": ["number"],
          "title": "Tasa de decaimiento (online)",
          "description": "Parámetro kappa en (0.5, 1.0] que controla la velocidad de aprendizaje en modo online.",
          "default": 0.7,
          "exclusiveMinimum": 0.5,
          "maximum": 1.0,
          "nullable": false
        },
        "learning_offset": {
          "type": ["number"],
          "title": "Offset de aprendizaje (online)",
          "description": "Parámetro tau_0 (> 0) que atenúa las primeras iteraciones en modo online.",
          "default": 10.0,
          "exclusiveMinimum": 0.0,
          "nullable": false
        },
        "batch_size": {
          "type": ["integer"],
          "title": "Tamaño de lote (online)",
          "description": "Cantidad de documentos por mini-batch en modo online.",
          "default": 128,
          "minimum": 1,
          "nullable": false
        },
        "min_df": {
          "type": ["integer"],
          "title": "Mínimo de documentos por palabra (min_df)",
          "description": "En cuántos documentos (hilos) debe aparecer un término para entrar al vocabulario.",
          "default": 2,
          "minimum": 1,
          "nullable": false
        },
        "max_df": {
          "type": ["number"],
          "title": "Proporción máxima de documentos (max_df)",
          "description": "Fracción máxima de documentos (0.0, 1.0] en que puede aparecer un término antes de descartarse por demasiado frecuente.",
          "default": 0.95,
          "exclusiveMinimum": 0.0,
          "maximum": 1.0,
          "nullable": false
        },
        "max_features": {
          "type": ["integer", "null"],
          "title": "Tamaño máximo de vocabulario",
          "description": "Cantidad máxima de términos más frecuentes a conservar. Null no impone límite.",
          "default": null,
          "minimum": 1,
          "nullable": true
        },
        "top_n_words": {
          "type": ["integer"],
          "title": "Palabras por tópico",
          "description": "Cantidad de palabras clave principales que describen cada tópico.",
          "default": 10,
          "minimum": 1,
          "nullable": false
        },
        "stopwords_archivo": {
          "type": ["string", "null"],
          "title": "Stopwords adicionales",
          "description": "Archivo opcional en lib/preprocessing/hardware (ej. spanish.txt). Null si el pipeline ya quitó las stopwords.",
          "default": null,
          "nullable": true
        },
        "seed": {
          "type": ["integer", "null"],
          "title": "Semilla Random",
          "description": "Semilla aleatoria para reproducibilidad. Null no fija semilla.",
          "default": 42,
          "minimum": 0,
          "nullable": true
        }
      },
      "required": [
        "unidad",
        "num_topics",
        "max_iter",
        "learning_method",
        "min_df",
        "max_df",
        "top_n_words"
      ]
    }',
    'Latent Dirichlet Allocation - Modelo generativo sobre hilos concatenados',
    1
);
```

`unidad`, `embeddings` y `derivar_hilos` no son hiperparámetros del algoritmo: los separa `separar_config` antes de construir el modelo.
