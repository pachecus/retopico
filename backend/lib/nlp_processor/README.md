# nlp_processor

Librería matemática pura encargada de la implementación de los modelos de generación de tópicos (por ejemplo, BTM, LLM estilo TopicGPT, BERTopic, LDA) bajo la interfaz unificada `BaseTopicModel`.

## Diseño y Desacoplamiento

- Esta librería **NO** interactúa directamente con la base de datos (MariaDB) ni con SQLAlchemy.
- Opera exclusivamente con estructuras de datos en memoria (listas, arrays de NumPy, DataFrames, diccionarios).
- La extracción de datos desde la BD, el filtrado (por ejemplo, mediante un snapshot de mensajes y fechas) y la persistencia de los resultados generados por el modelo son responsabilidad del orquestador (`backend/orchestrators/processing/`).

## Arquitectura

El paquete exporta principalmente:

- **`BaseTopicModel`**: Clase abstracta que define la interfaz que deben cumplir todos los modelos.
- **`BTMModel`**: Implementación de Biterm Topic Model optimizada para textos cortos.
- **`BERTopicModel`**: BERTopic sobre embeddings precalculados (ver más abajo).
- **`LLMTopicModel`**: Tópicos descubiertos y asignados por un LLM de HuggingFace (estilo TopicGPT), con el proceso que define su prompt. Qué hace y cómo configurarlo: `models/README.md`, sección 4.
- **`obtener_clase`**: Función para instanciar dinámicamente un modelo dado su nombre registrado.
- **`MODELOS`**: Diccionario de registro de clases de modelos disponibles.
- **`ejecutar_modelo`**: Entrena o carga un modelo, lo aplica a unos textos y devuelve tópicos y asignaciones en memoria, sin saber de dónde salen los textos ni adónde va el resultado. Lo comparten el orquestador con base de datos y el ejecutor del cluster.
- **`separar_config`**: Divide `params_mi` en hiperparámetros del algoritmo y configuración de ejecución (`unidad`, `derivar_hilos`, `embeddings`).
- **`Asignaciones`** y **`normalizar_asignaciones`**: Un tópico por documento con su score, y la conversión desde lo que devuelve `transform()` (una matriz o un `Asignaciones`).

*(Nota: Todo lo relacionado a los pipelines de limpieza de texto está en su propia librería y documentado en `backend/lib/preprocessing/README.md`)*.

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

Dependencias en `requirements-bertopic.txt`, separadas de las de BTM. Las pruebas del encoder real se activan con la variable `EMBEDDINGS_MODELO_PRUEBA` (ver `tests/nlp_processor/test_embeddings_hf.py`).

## BERTopic

`BERTopicModel` agrupa mensajes por cercanía semántica: UMAP reduce los embeddings, HDBSCAN agrupa y c-TF-IDF elige las palabras clave de cada grupo. Lo que HDBSCAN no ubica queda en el tópico **-1**, que se guarda como "Sin tópico" con la marca `is_outlier_dt` (solo informativa).

- **Los embeddings no los calcula el modelo.** La clase declara `REQUIERE_EMBEDDINGS` y `ejecutar_modelo` los calcula con el modelo de HuggingFace de la clave `embeddings` de la instancia, sobre el texto del pipeline del run, y se los pasa a `fit`/`transform`. Se guardan en `MODELOS_DIR/embeddings/run_{id_r}/`.
- **El score no es una distribución.** En un run de entrenamiento es la fuerza de pertenencia al grupo que da HDBSCAN (0 para los outliers). No se compara con el P(z|d) de BTM.
- **Se guarda con safetensors en un directorio** (`modelo_{id_mi}/`), no con pickle: pesa kilobytes y no exige el mismo entorno para cargarlo. A cambio no guarda UMAP ni HDBSCAN, así que un run de **inferencia** asigna mensajes nuevos por similitud con cada tópico: ese score es una similitud coseno, distinta de la del entrenamiento, y el log lo avisa (`bertopic_score_es_similitud`).
- **Las stopwords solo afectan a las palabras clave**, no al texto que se embebe (ver abajo). Salen de `lib/preprocessing/hardware/`, el mismo directorio que usa `delete_stopwords`, que no se versiona: cada entorno tiene que tener el archivo.
- **Por defecto entrena sin textos repetidos** (`sin_duplicados`, se apaga desde la instancia). Un mismo texto publicado muchas veces (pegado en varios hilos, un bot) forma un grupo tan denso que HDBSCAN lo separa como un tópico y deja todo lo demás en una sola masa: en un día de 3118 mensajes, 18 copias de la misma pregunta dejaban 2 tópicos, y sin ellas salieron 28. `fit` entrena con un ejemplar de cada texto (sin distinguir mayúsculas ni espacios de más) y le da a cada copia el tópico y el score de su ejemplar, así todos los mensajes quedan asignados. El log lo avisa con `bertopic_duplicados`.
- **`cluster_selection_method` va en `eom`** salvo para experimentar: con los duplicados fuera, `leaf` da una cantidad de tópicos parecida pero deja más mensajes sin tópico.
- **`min_df` cuenta tópicos, no mensajes.** BERTopic junta los mensajes de cada tópico en un solo documento antes de elegir las palabras clave, así que el `min_df` del vectorizador es en cuántos tópicos tiene que aparecer una palabra. Va en 1: más alto saca justo las palabras que distinguen a cada tópico, y si salen menos tópicos que el valor, la corrida falla con un error de scikit-learn (`max_df corresponds to < documents than min_df`).
- **`0` y `""` valen como "no usar"** en `min_samples`, `nr_topics` y `stopwords_archivo`, porque el formulario de instancias del frontend nunca manda `null`.
- **Todo lo que falla por configuración falla al arrancar**, antes de calcular los embeddings.

### Las stopwords van en la instancia, no en el pipeline

BERTopic usa el texto del pipeline para dos cosas que necesitan lo contrario:

- **Los embeddings necesitan la oración completa.** El modelo de sentence-transformers aprendió con frases naturales y entiende peor un texto al que le faltan las palabras chicas. Además, algunas stopwords cambian el tema: "gente sin casa" habla de personas en situación de calle, y sin el "sin" queda "gente casa", que puede ser cualquier cosa sobre viviendas; "fuera de juego" es fútbol, y sin "fuera de" queda solo "juego".
- **Las palabras clave necesitan que no estén.** c-TF-IDF elige las palabras que más pesan en cada grupo, y sin filtro elige "que, de, la, el" para casi todos los tópicos.

Por eso el pipeline de BERTopic (el de embeddings, en el README de `lib/preprocessing`) deja las stopwords en el texto, y la instancia las saca con `stopwords_archivo` (`spanish.txt` por defecto) solo al elegir las palabras clave. Es el `stop_words` del vectorizador de BERTopic: no cambia el texto guardado ni los embeddings.

BTM es distinto: cuenta palabras sin leer oraciones, así que ahí las stopwords se sacan en el pipeline (el de bolsa de palabras).

## Registro de Modelos

Se deja una serie de inserts para agregar los modelos base a la BD:

- **BTM** (Biterm Topic Model).
- **BERTopic**, más abajo.
- **LLM**, más abajo.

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

`embeddings` y `derivar_hilos` no son hiperparámetros del algoritmo: los separa `separar_config` antes de construir el modelo.

- **LLM** (tópicos descubiertos y asignados por un LLM de HuggingFace; ver `models/README.md`, sección 4). No ajusta pesos como BTM, pero su `fit` descubre la lista de tópicos y la guarda en el `.pkl`, por eso `trainable_mdl` va en 1. El parámetro `prompt` lleva `"x-catalogo": "prompts"`: el front lo muestra como un selector de los prompts del catálogo (`lib/prompts_llm`), no como un texto libre.

```sql
INSERT INTO model (name_mdl, params_mdl, desc_mdl, trainable_mdl)
VALUES (
    'LLM',
    '{"type": "object", "properties": {"model": {"type": ["string"], "title": "Modelo de HuggingFace", "description": "Id del modelo en el Hub (ej. Qwen/Qwen2.5-1.5B-Instruct, google/gemma-2-2b-it). Sirve cualquier modelo de generación de texto, instruct o base. Los que piden aceptar una licencia (Gemma, Llama) necesitan un token de HuggingFace en la máquina.", "default": "Qwen/Qwen2.5-1.5B-Instruct", "nullable": false}, "prompt": {"type": ["string"], "title": "Prompt", "description": "Prompt del catálogo (página Prompts). Su estrategia define la forma del proceso: qué pedidos se le hacen al LLM y en qué orden.", "nullable": false, "x-catalogo": "prompts"}, "prompt_format": {"type": ["string"], "title": "Formato del prompt", "description": "auto (recomendado): chat si el modelo trae plantilla de chat, completion si no. chat: modelos instruct. completion: modelos base, que siguen mejor los ejemplos que la consigna.", "default": "auto", "enum": ["auto", "chat", "completion"], "nullable": false}, "num_topics": {"type": ["integer"], "title": "Máximo de tópicos (K)", "description": "Tope de tópicos, sin contar «Otros». Según la estrategia es un tope duro o una sugerencia.", "default": 20, "minimum": 1, "nullable": false}, "sample_size": {"type": ["integer"], "title": "Mensajes para descubrir", "description": "Cuántos mensajes se leen para descubrir los tópicos. 0 = todos. La asignación siempre recorre todos.", "default": 500, "minimum": 0, "nullable": false}, "lote_descubrimiento": {"type": ["integer"], "title": "Mensajes por pedido al descubrir", "description": "1 = de a uno; 0 = todos en un solo pedido. Más grande es más rápido, pero un modelo chico se pierde con lotes largos.", "default": 20, "minimum": 0, "nullable": false}, "lote_asignacion": {"type": ["integer"], "title": "Mensajes por pedido al asignar", "description": "1 = de a uno; 0 = todos en un solo pedido.", "default": 20, "minimum": 0, "nullable": false}, "max_chars_per_message": {"type": ["integer"], "title": "Largo máximo de cada mensaje", "description": "Cada mensaje se recorta a esta cantidad de caracteres dentro del prompt.", "default": 500, "minimum": 1, "nullable": false}, "max_new_tokens": {"type": ["integer"], "title": "Largo máximo de la respuesta", "description": "Tokens que puede generar el LLM en cada pedido. Si queda corto, la respuesta se corta y no se puede leer.", "default": 2048, "minimum": 1, "nullable": false}, "temperature": {"type": ["number"], "title": "Temperatura", "description": "0 = lo más determinista posible (recomendado).", "default": 0.0, "minimum": 0.0, "nullable": false}, "seed": {"type": ["integer"], "title": "Semilla", "description": "Semilla para elegir la muestra de descubrimiento.", "default": 42, "nullable": false}, "dispositivo": {"type": ["string"], "title": "Dispositivo", "description": "cpu o cuda (GPU). La GPU nunca se elige sola: se usa solo si se pide acá.", "default": "cpu", "enum": ["cpu", "cuda"], "nullable": false}, "precision": {"type": ["string"], "title": "Precisión", "description": "float32 o bfloat16 (la mitad de memoria; en CPU puede ser más lento).", "default": "float32", "enum": ["float32", "bfloat16"], "nullable": false}, "hilos": {"type": ["integer", "null"], "title": "Hilos de CPU", "description": "Hilos que usa torch. Vacío: todos los núcleos. En el cluster lo fija SLURM.", "minimum": 1, "nullable": true}, "trust_remote_code": {"type": ["boolean"], "title": "Permitir código del modelo", "description": "Algunos modelos del Hub traen código propio que hay que ejecutar para cargarlos. Activar solo con modelos de confianza.", "default": false, "nullable": false}, "embeddings": {"type": ["string", "null"], "title": "Modelo de embeddings", "description": "Sólo para las estrategias que agrupan los mensajes con embeddings: nombre de un modelo de sentence-transformers. Vacío en las demás.", "nullable": true}, "derivar_hilos": {"type": ["boolean"], "title": "Calcular tópicos por hilo", "description": "Además de mensaje-tópico, calcula hilo-tópico a partir de los mensajes.", "default": true, "nullable": false}}, "required": ["model", "prompt", "prompt_format", "num_topics", "sample_size", "lote_descubrimiento", "lote_asignacion", "max_chars_per_message", "max_new_tokens", "temperature", "seed", "dispositivo", "precision"]}',
    'LLM - Tópicos descubiertos y asignados por un modelo de lenguaje de HuggingFace, con el proceso que define el prompt (estrategia)',
    1
);
```

`dispositivo`, `precision`, `hilos`, `trust_remote_code`, `embeddings` y `derivar_hilos` no son hiperparámetros del modelo: los separa `separar_config` antes de construirlo.
