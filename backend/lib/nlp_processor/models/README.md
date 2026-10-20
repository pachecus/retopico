# Modelos de Tópicos (`nlp_processor.models`)

[← Volver al índice](../../../../README.md#mapa-de-la-documentación)

Este módulo contiene las implementaciones de los algoritmos de Topic Modeling utilizados en **uy-social-topic-modeling**.

> **Nota para Agentes IA y Desarrolladores:**  
> Este documento resume las decisiones de arquitectura, diseño y contratos acordados para este módulo. Toda implementación nueva debe alinearse con los principios aquí descritos.

---

## 1. Principio Fundamental: Librería Matemática Pura

`nlp_processor` (y en particular `models`) está diseñado como una **librería matemática/algorítmica pura**, análoga a bibliotecas como *scikit-learn* o *Gensim*.

- **Cero acoplamiento con la Base de Datos:** Este módulo **NO** importa SQLAlchemy, sesiones, modelos de base de datos ni realiza consultas SQL.
- **Entrada y Salida en Memoria:** Opera exclusivamente con estructuras de datos estándar de Python y librerías científicas (`list[str]`, `numpy.ndarray`, `pandas.DataFrame`, `dict`).
- **Orquestación Externa:** El ciclo completo de vida (leer mensajes limpios de la BD, filtrar por snapshot/fechas, invocar al modelo y persistir los resultados en `dynamic_topics`, `message_dt` y `thread_dt`) es responsabilidad exclusiva del orquestador en [`backend/orchestrators/processing/`](../../../orchestrators/processing/README.md) a través de funciones CRUD en `backend/lib/db_manager/crud.py`.

---

## 2. Decisiones de Diseño Clave

### A. Sin Factory innecesaria (Idiomatic Library Style)
Se descartó el uso de un `model_factory.py` dentro de la librería. Las clases de modelos se exportan directamente desde `models/`. El string del catálogo de BD (`model.name_mdl`, ej. `"BTM"`) se mapea a la clase correspondiente con un simple diccionario de registro (*registry*), que vive en [`registro.py`](registro.py); el orquestador de procesamiento sólo llama a `obtener_clase`.

### B. Contrato Estándar (`BaseTopicModel`)
Todos los modelos deben heredar de [`BaseTopicModel`](base.py) e implementar:
- `fit(texts, ids=None, **kwargs)`: Entrena el modelo sobre una secuencia de textos limpios.
- `transform(texts, ids=None, **kwargs)`: Infiere la asignación de tópicos. Devuelve `Any`, pero quien lo consume solo entiende dos formas (ver [`resultado.py`](../resultado.py)): una matriz `(n_docs, n_topics)`, de la que se toma el tópico más probable de cada fila (BTM), o un `Asignaciones` con un tópico y un score por documento (BERTopic, LDA, GSDMM, y el ETM, que manda al -1 los documentos sin palabras de su vocabulario). Cualquiera de las dos alcanza; un modelo nuevo no exige tocar nada más.
- `fit_transform(texts, ids=None, **kwargs)`: Ajusta e infiere sobre el mismo conjunto.
- `get_topics(top_n=10)`: Retorna una lista de diccionarios con `topic_id` (el índice que usa `transform`, puede ser -1) y `words` (pares palabra, peso). Opcionalmente `name` (nombre legible) e `is_outlier` (`True` para el grupo sin tópico, solo como marca).

Además de la interfaz abstracta, `ejecutar_modelo` ([`ejecucion.py`](../ejecucion.py)) espera tres convenciones: el constructor acepta `log=`, y la clase tiene `save(ruta)` y el método de clase `load(ruta, log=None)`. Y tres atributos opcionales de clase: `REQUIERE_EMBEDDINGS = True` si `fit`/`transform` necesitan `embeddings=` (los calcula `ejecutar_modelo`), `EXTENSION_ARTEFACTO` (`".pkl"` por defecto; `""` si el modelo se guarda en un directorio) y `UNIDAD_POR_DEFECTO` (`"mensaje"` por defecto; `"hilo"` en `LDAModel`).

### C. Preservación de IDs (`ids: Sequence[int]`)
- Para evitar problemas de desalineamiento de índices con los `id_m` o `id_t` de MariaDB (especialmente cuando documentos sin palabras/biterms suficientes reciben asignación outlier o probabilidad nula), los métodos reciben opcionalmente los identificadores originales.

### D. Separación de Preprocesamiento
- El modelo **asume que los textos ya llegan limpios y normalizados** desde el orquestador. El modelo no ejecuta limpieza de expresiones regulares, URLs o stopwords generales en crudo (salvo el control de vocabulario interno como `min_df`/`max_df`/`max_features` del vectorizador).

### E. Serialización de Artefactos de Modelo
- Los modelos entrenados se serializan y se guardan en disco mediante `ejecutar_modelo`: BTM, BDP, LDA y GSDMM con `pickle` (`modelo_{id_mi}.pkl`), BERTopic y el ETM con safetensors en un directorio (`modelo_{id_mi}/`). El pickle de GSDMM solo trae arrays de numpy, el vocabulario y los hiperparámetros. Un pickle solo se carga bien con las mismas versiones de Python y de las dependencias con las que se guardó: si un modelo se entrena en un entorno (el cluster) y se carga en otro (el orquestador local), los `requirements` tienen que coincidir. Esto permite que posteriores corridas de inferencia sobre la misma instancia de modelo puedan cargar el estado entrenado y clasificar textos de manera consistente, sin necesidad de re-entrenar.

---

## 3. Biterm Topic Model (BTM), Biterm Dirichlet Process (BDP) y Latent Dirichlet Allocation (LDA)

### ¿Por qué BTM y BDP por mensaje, y LDA por hilo?
En redes sociales y foros (comentarios de YouTube, posts breves), los mensajes individuales son muy cortos. Modelos tradicionales como LDA sufren de *sparsity* severa cuando se aplican a mensajes sueltos porque asumen co-ocurrencia rica dentro de cada documento:

- **BTM (`BTMModel`)** resuelve esto operando sobre `unidad = "mensaje"` pero modelando la co-ocurrencia de pares de palabras (**biterms**) agregados a nivel de **todo el corpus global** (`bitermplus`).
- **BDP (`BDPModel`)** también opera sobre `unidad = "mensaje"` con los biterms de todo el corpus, pero es no paramétrico: reemplaza el prior fijo por un **Proceso de Dirichlet** (*Chinese Restaurant Process* en un muestreador de Gibbs colapsado acelerado con `numba`), descubriendo dinámicamente la cantidad de tópicos según el parámetro de concentración `alpha` y podando micro-tópicos residuales mediante `min_biterms`.
- **LDA (`LDAModel`)** resuelve la dispersión operando por defecto sobre `unidad = "hilo"`: todos los mensajes limpios de un mismo hilo (`id_t`) dentro del alcance del run se concatenan en orden de `id_m` para formar un único documento con contexto léxico suficiente (`scikit-learn`).

### Consideraciones técnicas para BTM y BDP:
1. **Extracción de biterms:** Ambos modelos utilizan las utilidades de `bitermplus` (`get_words_freqs`, `get_vectorized_docs`, `get_biterms`) para garantizar consistencia exacta en el vocabulario y en los pares de palabras.
2. **Textos con menos de 2 palabras:** Un texto de longitud menor a 2 genera 0 biterms ($\binom{1}{2} = 0$). `BTMModel` y `BDPModel` manejan estos casos sin lanzar excepciones fatales ni desfasar los `id_m`.
3. **Dependencias Docker:** La imagen de `orchestrators/processing` requiere compiladores C++ (`gcc`, `g++`) si no se encuentra un wheel binario precompilado de `bitermplus` para la versión de Python del contenedor.

---

## 4. Embedded Topic Model (ETM)

### ¿Por qué ETM?
LDA y BTM describen cada tópico como una distribución libre sobre el vocabulario: una palabra que aparece poco tiene poca evidencia y casi nunca llega a las palabras principales de un tópico, aunque signifique lo mismo que otra frecuente. El ETM (Dieng, Ruiz y Blei, 2020) pone palabras y tópicos en un mismo espacio de embeddings: cada palabra es un vector ρ_v, cada tópico un vector α_k, y la distribución de palabras del tópico es β_k = softmax(ρ α_k). Dos palabras con vectores parecidos reciben pesos parecidos en el mismo tópico, así que las palabras raras se apoyan en las frecuentes que se parecen a ellas. En el paper eso da tópicos más coherentes que LDA con vocabularios grandes y con stopwords.

Las proporciones de cada documento, θ_d, siguen una logística normal y se infieren con un encoder (un VAE): una red que lee la bolsa de palabras del documento y da la media y la varianza de θ_d. Se entrena maximizando el ELBO por mini-batches.

### Implementación
`ETMModel` ([`etm.py`](etm.py)) es un port de la implementación de referencia de los autores ([adjidieng/ETM](https://github.com/adjidieng/ETM), MIT), no una librería instalada: `OCTIS` fija `scikit-learn==1.1.0` y `scipy<1.13`, que no conviven con las versiones del proyecto, y `embedded-topic-model` (sin releases desde 2023) arrastra nltk y gensim y tiene su propio formato de corpus y de guardado. La red tiene los mismos módulos y los mismos nombres que la de la referencia, y reproduce su cuenta:

- **Encoder**: dos capas de `t_hidden_size` con la activación `theta_act`, y de ahí μ y log σ² de θ. Al entrenar se muestrea con el truco de reparametrización; al inferir, θ = softmax(μ), sin muestrear.
- **Entrada y pérdida**: el encoder lee la bolsa de palabras normalizada por el largo del documento; la reconstrucción usa los conteos, `−Σ bow · log(θβ + 1e-6)`. La pérdida es esa reconstrucción más la KL contra una normal estándar, cada una promediada en el batch.
- **Optimización**: Adam (u otro de los de la referencia) con `lr` 0.005, `weight_decay` 1.2e-6, batches de 1000 y recorte opcional del gradiente (`clip`).
- **ρ pre-entrenado** (`embeddings_palabras: skipgram`): como `skipgram.py` de la referencia, un word2vec skip-gram sobre el texto del corpus (por defecto con sus valores: ventana 4 y 10 muestras negativas), del que se toman los vectores de las palabras del vocabulario. La referencia lo corre como un paso aparte que escribe un archivo; acá corre adentro de `fit`, antes del ETM. Con `entrenar_embeddings` en falso, ρ queda fijo, como en la variante del paper con embeddings pre-entrenados.
- **ρ desde un archivo** (`embeddings_palabras: archivo`): como `--emb_path` en la referencia, vectores en formato texto de word2vec/fastText, de los que se toman los de las palabras del vocabulario. La referencia exige que estén todas; acá las que faltan se aprenden o se descartan (`vectores_faltantes`).

Se aparta de la referencia en tres cosas: no hay conjunto de validación ni se elige la mejor época (entrena `epochs` épocas sobre todo el corpus del run), no está la activación `glu` (parte la dimensión a la mitad y la segunda capa del encoder no la recibe: en la referencia falla igual) y el vocabulario no sale de un preprocesamiento propio sino del texto del pipeline (abajo).

Se comparó con `embedded-topic-model` 1.2.1, que también es un port de la referencia, sobre 20 Newsgroups y con los mismos hiperparámetros: con la misma semilla, los dos dan los mismos pesos y las mismas métricas, de 20 a 200 épocas (medido en octubre de 2026).

### Consideraciones técnicas para el ETM:
1. **El vocabulario lo arma el modelo**, separando el texto por espacios: no vuelve a tokenizar lo que dejó el pipeline. Entran las palabras que aparecen en al menos `min_df` documentos y en no más de la proporción `max_df`; `max_vocab` se queda con las más frecuentes. Mismo criterio que `CountVectorizer`.
2. **Documentos sin palabras del vocabulario**: no entran al entrenamiento (su bolsa normalizada sería 0/0) y `transform` los manda al tópico **-1** con score 0. El encoder igual daría un θ para ellos, pero saldría de los sesgos de la red y no del texto. `get_topics` suma el -1 ("Sin tópico", `is_outlier`) solo si el último `transform` asignó alguno; `ejecutar_modelo` llama a `transform` antes que a `get_topics`.
3. **Se guarda en un directorio** `modelo_{id_mi}/`: los pesos en `pesos.safetensors` y los hiperparámetros y el vocabulario en `uy_meta.json`. La API solo reconoce un `.pkl` o una carpeta, y una carpeta ya va y viene del cluster comprimida. `load` rechaza un formato que no conoce.
4. **torch y gensim se importan adentro de las funciones**: `import lib.nlp_processor` sigue funcionando en un entorno que solo corre BTM, e inferir con un modelo de `skipgram` o `archivo` no necesita gensim ni el archivo de vectores (ρ se guarda con los pesos).
5. **Reproducible**: `seed` fija los pesos iniciales, el orden de los batches y el muestreo, sin tocar el estado global de torch de quien llama, y la semilla del skip-gram, que solo es reproducible con `skipgram_hilos` en 1, el default.
6. **ρ fijo en parte**: con `archivo`, `aprender` y `entrenar_embeddings` en falso, solo las filas de las palabras que faltaban se entrenan. Anular su gradiente no alcanza, porque Adam con `weight_decay` y su momento también mueven una fila con gradiente cero: el gradiente de las filas fijas se anula (para que no cuente en `clip`) y además se restauran después de cada paso.

---

## 5. Estructura de Archivos del Módulo

```
backend/lib/nlp_processor/
├── __init__.py                  # Exporta la API pública del paquete
├── ejecucion.py                 # ejecutar_modelo, separar_config
├── resultado.py                 # Asignaciones, normalizar_asignaciones
├── embeddings/                  # Embeddings a .npy (ver ../README.md)
└── models/
    ├── __init__.py              # Exporta las clases de modelos y el registro
    ├── README.md                # Este documento de contexto
    ├── _stopwords.py            # Lectura compartida de listas de stopwords
    ├── base.py                  # Interfaz abstracta BaseTopicModel y _SinLog
    ├── bdp.py                   # Implementación de BDPModel (Biterm Dirichlet Process)
    ├── bertopic_model.py        # Implementación de BERTopicModel (ver ../README.md)
    ├── btm.py                   # Implementación de BTMModel (bitermplus)
    ├── etm.py                   # Implementación de ETMModel (PyTorch, ver ../README.md)
    ├── gsdmm.py                 # Implementación de GSDMMModel (numpy, ver ../README.md)
    ├── lda.py                   # Implementación de LDAModel (scikit-learn)
    └── registro.py              # name_mdl -> clase
```

---

## 6. Estado Actual

1. **Modelos:** BTM (`btm.py`, con `bitermplus`), BDP (`bdp.py`, Proceso de Dirichlet sobre biterms), BERTopic (`bertopic_model.py`, con embeddings precalculados), LDA (`lda.py`, con `scikit-learn`, operando con `unidad = "hilo"`), GSDMM (`gsdmm.py`, implementación propia en numpy, validada contra la de los autores) y ETM (`etm.py`, con PyTorch; embeddings de palabras aprendidos junto con el modelo, de un skip-gram sobre el corpus o de un archivo pre-entrenado).
2. **Ejecución:** `ejecutar_modelo` corre cualquier modelo del registro igual en el orquestador local (`orchestrators/processing`) y en el cluster ([`orchestrators/modeling_standalone`](../../../orchestrators/modeling_standalone/README.md)). Entrena o infiere, y guarda y carga el modelo entrenado.
3. **Persistencia en BD:** `crud.guardar_resultado_modelo` guarda tópicos (`dynamic_topics`, con palabras clave e índice), asignaciones por mensaje (`message_dt`) y asignaciones por hilo (`thread_dt`), tanto cuando el modelo opera por `"mensaje"` como cuando opera por `"hilo"`. La usan el orquestador y el importador de resultados del cluster.
