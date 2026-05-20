# uy-social-topic-modeling
Análisis de tópicos en redes sociales con participación uruguaya mediante técnicas de NLP.

---

## Pipeline — Flujo completo (`bert-experiment.py`)

### Paso 0: Setup

Antes de que corra cualquier lógica, el script hace tres cosas:

- **`load_dotenv()`** lee el archivo `.env` del proyecto e inyecta su contenido como variables de entorno. Así `YT_API_KEY` queda disponible sin hardcodear secrets en el código.
- **`nltk.download('stopwords', quiet=True)`** asegura que el corpus de stopwords de NLTK esté en disco. La lista de stopwords en español es simplemente un archivo de texto con ~300 palabras muy comunes ("de", "la", "que", "en"...).
- **`sys.stdout.reconfigure(encoding='utf-8', errors='replace')`** fuerza la salida de consola a UTF-8. En Windows, la codificación por defecto (cp1252) rompe o corrompe cuando encuentra caracteres acentuados o emojis, que aparecen constantemente en comentarios de YouTube.

---

### Paso 1: Recolección de datos de YouTube

#### Qué es la YouTube Data API v3

Es una API REST de Google que permite consultar la base de datos de YouTube programáticamente. Se autentica con un API key y permite pedir información sobre canales, videos, playlists y comentarios. Cada request consume "quota units" — Google otorga 10.000 unidades por día gratis.

#### `get_video_ids` — encontrar los últimos N videos

Los canales de YouTube tienen una playlist oculta llamada "uploads playlist" que contiene automáticamente todos los videos del canal en orden cronológico inverso (más nuevos primero). Es la forma más confiable de obtener los videos de un canal.

La función primero llama a `youtube.channels().list(forHandle=handle)` para obtener el ID de esa playlist, y luego `youtube.playlistItems().list(maxResults=N)` para obtener los últimos N videos.

#### `get_comments_for_video` — paginación

El endpoint `commentThreads().list()` devuelve como máximo 100 comentarios por llamada. Para obtener más se usa **paginación**: cada respuesta incluye un campo `nextPageToken` (un cursor), que se pasa como `pageToken` en la siguiente request para obtener la página siguiente.

La función hace un loop colectando hasta `COMMENTS_PER_VIDEO` comentarios, deteniéndose cuando alcanza el límite o cuando no hay más `nextPageToken`. `textFormat="plainText"` evita que YouTube devuelva HTML embebido en los textos.

#### `collect_all_comments` — orquestación

Itera sobre los 10 handles de canales, recolecta IDs de videos, luego comentarios de cada video, y acumula todo en una lista plana de strings. Al final de este paso se tienen potencialmente decenas de miles de comentarios en crudo, todos mezclados sin importar de qué canal o video provienen.

---

### Paso 2: Preprocesamiento de texto en español

Los comentarios crudos son extremadamente ruidosos: URLs, emojis, hashtags, números, puntuación, usernames y sobre todo **stopwords** — palabras de alta frecuencia que no aportan significado temático.

El pipeline de preprocesamiento hace tres cosas por comentario:

**Lowercase** — `text.lower()` normaliza la capitalización. "Fútbol", "FÚTBOL" y "fútbol" deben tratarse como la misma palabra.

**Filtrado de caracteres con regex** — `re.sub(r'[^a-záéíóúüñ\s]', ' ', text)` elimina todo lo que no sea una letra española o espacio en blanco. Cubre números, puntuación, emojis, URLs, menciones (`@alguien`) y hashtags. La clase de caracteres `a-z` cubre el Latin básico, y `áéíóúüñ` los caracteres propios del español.

**Eliminación de stopwords** — La lista de stopwords en español de NLTK contiene palabras como: *de, la, que, el, en, y, a, los, del, se, las, por, un, para, con...* Si se incluyeran, dominarían el modelo de tópicos — todos los temas se verían iguales. Al eliminarlas, quedan las palabras de contenido semánticamente significativas: sustantivos, verbos, adjetivos que describen de qué se está hablando. También se filtran tokens de menos de 3 caracteres.

> **Nota importante:** BilmaLAT entiende oraciones completas incluyendo stopwords — fue entrenado con texto natural. Sin embargo, BERTopic usa el texto preprocesado no para el paso de embeddings, sino para la extracción de keywords mediante **c-TF-IDF** (explicado más abajo). Para esa extracción, el texto sin stopwords produce etiquetas de tópicos mucho más limpias.

---

### Paso 3: Embeddings con BilmaLAT — el corazón de la comprensión semántica

#### Qué es BERT

BERT (Bidirectional Encoder Representations from Transformers) es un modelo de lenguaje publicado por Google en 2018. Su innovación fue el **contexto bidireccional** — lee una oración de izquierda a derecha *y* de derecha a izquierda simultáneamente, de modo que la representación de cada palabra es influenciada por todas las demás palabras de la oración.

#### La arquitectura Transformer

Un Transformer está construido sobre **mecanismos de atención**. La idea clave: para cada palabra (o token), el modelo computa una suma ponderada de todas las demás palabras de la oración, donde los pesos representan "qué tan relevante es esa otra palabra para entender esta palabra en este contexto".

Por ejemplo, en "el partido fue increíble, nacional ganó", la palabra "ganó" debería atender fuertemente a "nacional" (el equipo) y "partido" (el juego), y menos a "fue" o "el". El mecanismo de atención aprende estos pesos automáticamente durante el entrenamiento.

BERT apila 12 de estas capas de atención. Cada capa refina las representaciones de los tokens, construyendo desde patrones simples (co-ocurrencia de palabras) hasta conceptos semánticos abstractos (sentimiento, tipo de entidad, tópico).

#### Qué es BilmaLAT específicamente

`guillermoruiz/bilmaLAT` es un modelo tipo RoBERTa (variante mejorada de BERT) preentrenado específicamente en texto en **español latinoamericano**. Esto importa enormemente para comentarios uruguayos porque:

- Los modelos BERT en español estándar suelen estar entrenados en español ibérico (de España), con vocabulario y gramática distintos.
- El español latinoamericano tiene expresiones propias: "boludo", "pila" (=mucho), "fiaca", "re" (=muy), terminología futbolística regional, etc.
- BilmaLAT fue entrenado en texto de Argentina, Uruguay, Chile, etc., por lo que ha visto estos patrones y los codifica significativamente.

El modelo toma texto como entrada y produce un **vector de 768 dimensiones** por cada token de la oración.

#### Tokenización

Antes de que el modelo procese texto, este debe convertirse a números. Esto es lo que hace `AutoTokenizer`.

BERT usa **tokenización WordPiece**. El vocabulario contiene ~30.000 entradas: palabras comunes como token único, y palabras raras o desconocidas divididas en sub-palabras. Por ejemplo:

- "fútbol" → `["fútbol"]` (suficientemente común para tener su propio token)
- "uruguayísimo" → `["uruguay", "##ísimo"]` (el prefijo `##` significa "continuación del token anterior")

También se agregan dos tokens especiales siempre:
- `[CLS]` — al inicio de cada input
- `[SEP]` — al final

#### Ejecución del modelo y mean pooling

```python
outputs = model(**inputs)
embedding = outputs.last_hidden_state.mean(dim=1)
```

`outputs.last_hidden_state` tiene shape `[1, longitud_secuencia, 768]` — un vector de 768 dimensiones por cada token de la secuencia.

Para obtener un único vector que represente el *comentario completo*, el código hace **mean pooling**: promedia todos los vectores de tokens en uno. El resultado es shape `[768]`.

El embedding resultante es una **huella semántica** del comentario. Comentarios con significado similar — aunque usen palabras diferentes — tendrán vectores cercanos en el espacio de 768 dimensiones. Por ejemplo:

- "tremendo partido ayer" y "qué partidazo el de anoche" → vectores muy cercanos (mismo significado)
- "tremendo partido ayer" y "inflación sube otra vez" → vectores muy lejanos (tópicos completamente distintos)

---

### Paso 4: BERTopic — Descubrimiento de Tópicos

BERTopic encadena tres algoritmos separados. Vale la pena entender cada uno en profundidad.

#### Qué es el modelado de tópicos

El modelado de tópicos es una tarea de NLP no supervisada: dado un conjunto grande de documentos (aquí: comentarios), descubrir automáticamente los "temas" o "tópicos" ocultos sin etiquetas humanas. Los enfoques clásicos como LDA (Latent Dirichlet Allocation) trabajan encontrando patrones de co-ocurrencia de palabras. BERTopic es más poderoso porque trabaja a nivel de significado semántico (via embeddings BERT) en lugar de solo conteos de palabras.

---

#### Sub-paso A: UMAP — Reducción de Dimensionalidad

Ahora tenemos N documentos, cada uno representado como un vector de 768 dimensiones. 768 dimensiones es un espacio extremadamente alto-dimensional. Esto causa dos problemas:

1. **La maldición de la dimensionalidad**: en dimensiones muy altas, todos los puntos tienden a estar aproximadamente equidistantes entre sí. Esto hace que los algoritmos de clustering se comporten mal — no hay una noción significativa de "cercano" vs "lejano".
2. **Costo computacional**: hacer clustering en vectores de 768 dimensiones con decenas de miles de puntos es lento.

**UMAP** (Uniform Manifold Approximation and Projection) resuelve esto proyectando de 768 dimensiones a 5 dimensiones (configurado como `n_components=5`) preservando la *estructura local* — puntos que estaban cerca en 768D deben seguir cerca en 5D.

UMAP funciona así:
1. Construye un **grafo topológico difuso** en el espacio de alta dimensión: para cada punto, lo conecta a sus `n_neighbors` (aquí: 15) vecinos más cercanos con aristas ponderadas por distancia.
2. Optimiza un layout de baja dimensión que reproduce esta estructura de grafo tan fielmente como sea posible — similar a "desdoblar" una hoja de papel arrugada.

`metric='cosine'` mide distancias por el ángulo entre vectores, no por su longitud euclidiana. Esto es mejor para embeddings BERT porque la magnitud del vector es menos significativa que su dirección.

`min_dist=0.0` permite que los puntos se empaqueten apretadamente en el espacio de baja dimensión, creando clusters más densos y separables.

---

#### Sub-paso B: HDBSCAN — Clustering por Densidad

Después de que UMAP reduce cada comentario a un vector de 5 dimensiones, HDBSCAN agrupa esos puntos en tópicos.

**HDBSCAN** (Hierarchical Density-Based Spatial Clustering of Applications with Noise) difiere de algoritmos como K-Means en puntos clave:

- **No hay que especificar el número de clusters de antemano.** HDBSCAN descubre cuántos clusters hay a partir de la estructura de los datos.
- **Es basado en densidad**: busca regiones del espacio donde los puntos están apretados (densas), separadas por regiones de baja densidad. Cada región densa se convierte en un cluster (tópico).
- **Modela ruido explícitamente**: los puntos que no pertenecen a ninguna región densa son etiquetados como outliers (tópico `-1`). Esto es realista para datos de comentarios — muchos comentarios son únicos, fuera de tema, o demasiado cortos para pertenecer a algún cluster coherente.
- **Es jerárquico**: construye un árbol de posibles clusterings a diferentes umbrales de densidad y elige los más estables.

`min_cluster_size=10` significa que una región densa debe contener al menos 10 puntos para considerarse un tópico.

`prediction_data=True` almacena estructuras de datos extra durante el fitting para que nuevos documentos puedan asignarse a tópicos sin reentrenar.

Al final de HDBSCAN, cada comentario tiene una etiqueta de tópico: un entero (0, 1, 2, ...) para un tópico real, o `-1` para "outlier / no encaja en ningún tópico".

---

#### Sub-paso C: c-TF-IDF — Dar Nombres Significativos a los Tópicos

Hasta aquí los tópicos son solo clusters numerados de comentarios. Para entender *de qué trata* un tópico, BERTopic usa una versión modificada de **TF-IDF** llamada **c-TF-IDF** (class-based TF-IDF).

**TF-IDF estándar** mide qué tan importante es una palabra para un documento específico:
- **TF** (Term Frequency): ¿con qué frecuencia aparece esta palabra en este documento?
- **IDF** (Inverse Document Frequency): ¿qué tan común es esta palabra en *todos* los documentos? Las palabras que aparecen en casi todos los documentos (stopwords) son penalizadas.

**c-TF-IDF** adapta esto a tópicos en lugar de documentos:
1. Todos los documentos del mismo cluster se fusionan en un gigante "pseudo-documento".
2. Se computa TF-IDF: ¿con qué frecuencia aparece cada palabra en el pseudo-documento de *este* tópico vs. todos los demás?

El resultado es una lista ordenada de palabras únicamente características de cada tópico comparado con los demás. Estas se convierten en las keywords del tópico.

---

#### `generate_topic_labels()` — Etiquetas legibles

`generate_topic_labels(nr_words=4, separator=" | ")` genera etiquetas legibles por humanos como `"fútbol | partido | nacional | gol"` en lugar del formato por defecto `"0_fútbol_partido_nacional_gol"`. Llamar a `set_topic_labels(topic_labels)` escribe estas etiquetas de vuelta en el modelo, de modo que `get_topic_info()` y todas las llamadas posteriores las reflejan automáticamente en la columna `Name`.

---

### Flujo completo — Resumen visual

```
Comentarios de YouTube (strings crudos)
        │
        ▼
   Preprocesamiento
   (lowercase, eliminar no-español, eliminar stopwords)
        │
        ▼
   Strings preprocesados  ─────────────────────────────────────────────┐
        │                                                              │
        ▼                                                              │
   BilmaLAT (tokenizador + modelo RoBERTa)                            │
   Cada comentario → vector semántico de 768 dimensiones              │
        │                                                              │
        ▼                                                              │
   UMAP                                                                │
   768 dimensiones → 5 dimensiones (preservando estructura local)     │
        │                                                              │
        ▼                                                              │
   HDBSCAN                                                            │
   Agrupa los puntos 5D en tópicos (+ clase ruido -1)                 │
        │                                                              │
        ▼                                                              │
   c-TF-IDF  ◄──────────────────────────────────────────────────────────┘
   Por cada cluster: fusiona sus documentos, encuentra palabras distintivas
        │
        ▼
   generate_topic_labels()
   Etiquetas legibles + top palabras por tópico
```

El poder de este pipeline es que el *clustering* (qué pertenece junto) está guiado por comprensión semántica profunda via BilmaLAT, mientras que el *etiquetado* (cómo llamar a cada tópico) está guiado por la extracción de keywords interpretable de c-TF-IDF. Se obtiene tanto la precisión de los modelos de lenguaje neurales como la interpretabilidad del NLP clásico.

---

## Instalación

```bash
pip install bertopic transformers torch scikit-learn umap-learn hdbscan nltk google-api-python-client python-dotenv
```

Crear un archivo `.env` en la raíz del proyecto con:
## Requisito previo: Microsoft C++ Build Tools

`bitermplus` contiene código compilado en C++, por lo que necesitás tener las **Microsoft C++ Build Tools** instaladas antes de poder instalar las dependencias.

1. Descargalas desde: https://visualstudio.microsoft.com/visual-cpp-build-tools/
2. Ejecutá el instalador.
3. En la pantalla de selección de componentes, marcá **"Desarrollo para el escritorio con C++"**.
4. Instalá y reiniciá la terminal.

---

## Cómo correr el experimento

### 1. Crear el entorno virtual

```powershell
python -m venv .venv
```

### 2. Activarlo

```powershell
.venv\Scripts\activate
```

### 3. Instalar dependencias

```powershell
pip install -r requirements.txt
```

### 4. Configurar la API key

Creá un archivo `.env` en la raíz del proyecto con el siguiente contenido:

```
YT_API_KEY=tu_clave_aqui
```

## Uso

```bash
python bert-experiment.py
```
### 5. Correr el experimento

```powershell
python biterm_experiment.py
```

El script va a extraer comentarios de los últimos 10 videos de cada canal, preprocesarlos y correr el modelo BTM. Los tópicos encontrados se muestran en la terminal al finalizar.
