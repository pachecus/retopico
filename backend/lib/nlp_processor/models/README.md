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

## 5. LLM Topic Model (estilo TopicGPT)

`LLMTopicModel` (`name_mdl = "LLM"`) no estima distribuciones de palabras: le
pide a un LLM (un modelo local de HuggingFace, o Gemini por su API) que **lea
los mensajes, proponga tópicos y clasifique cada mensaje**. Cumple `BaseTopicModel`, así que el orquestador lo
entrena, lo guarda en `.pkl` y persiste sus resultados igual que a BTM.

Cuatro cosas se eligen por separado, porque son lo que se experimenta:

- **Quién responde**: `proveedor`, un modelo local de HuggingFace
  (`llm_hf.py`) o Gemini (`llm_gemini.py`). Los dos reciben la misma consigna y
  los mismos ejemplos, así que un mismo prompt sirve para comparar los dos.

- **Qué se le dice**: el prompt, un archivo del catálogo de
  [`lib/prompts_llm`](../../prompts_llm/README.md), con la consigna y de 0 a N
  ejemplos de cada fase.
- **Con qué forma**: la estrategia del prompt (`llm_estrategias/`), que decide
  qué pedidos se hacen y en qué orden.
- **De a cuánto**: `lote_descubrimiento`, `lote_asignacion` y `sample_size`.

Hay seis estrategias: `topicgpt` (abajo), `topicgpt_con_refinamiento`,
`una_pasada`, `etiquetar_y_agrupar`, `lista_fija` y `agrupar_y_nombrar` (esta
agrupa con embeddings y necesita `embeddings` en la instancia). Qué hace cada
una, sus fases y sus variables están en
[`lib/prompts_llm`](../../prompts_llm/README.md), y la explicación también se ve
en la página Prompts.

### La estrategia `topicgpt`

Adaptada de *TopicGPT* (Pham et al., NAACL 2024):

1. **Descubrimiento** (`fit`). Una muestra al azar de `sample_size` mensajes,
   de a `lote_descubrimiento`, junto con los tópicos encontrados hasta ese
   momento (los 100 más frecuentes). El LLM reusa uno o propone uno nuevo.
2. **Consolidación** (`fit`). Un único pedido con todos los candidatos y en
   cuántos lotes apareció cada uno; devuelve como máximo `num_topics`. Si la
   respuesta no es válida se reintenta una vez; si vuelve a fallar, el run
   termina en ERROR.
3. **Asignación** (`transform`). Cada mensaje a un tópico o a "Otros", de a
   `lote_asignacion`. Los que el LLM no devuelve se reintentan una vez y, si
   siguen sin respuesta, van a "Otros" (evento `llm_assign_failed_docs`). Los
   vacíos van directo a "Otros", sin gastar un pedido.

En el `.pkl` quedan la configuración, el prompt completo y la **lista de
tópicos** (no el LLM): una inferencia posterior clasifica con esa misma lista.

### En qué se diferencia de BTM

| | BTM | LLM |
|---|---|---|
| `transform()` | Matriz de probabilidades $P(z \mid d)$ | Matriz **one-hot** |
| Cantidad de tópicos | Exactamente `num_topics` | **Como máximo** `num_topics`, **más "Otros"** en la última columna |
| Palabras de `get_topics()` | Las más probables, con su peso | Con `palabras_clave: log_odds`, **las más distintivas de los mensajes asignados** a cada tópico (abajo). Si no, en TopicGPT y si el prompt lo pide, **salen de los mensajes**, con en cuántos lotes del descubrimiento apareció cada una como peso (ver el README de `lib/prompts_llm`). Si no, las **escribe el LLM**, todas con peso 1.0, y alguna puede no estar en el corpus (importa para las métricas de coherencia) |
| Determinismo | Con `seed`, sí | Con `temperature=0`, casi |

### Palabras clave por log-odds (`palabras_clave: log_odds`)

El LLM nombra, describe y asigna, pero no da las palabras clave: al terminar
cada `transform`, `_log_odds.py` junta los mensajes asignados a cada tópico y
elige las más distintivas con el log-odds con prior informativo de Monroe,
Colaresi y Quinn (2008, *Fightin' Words*). Cada tópico se compara contra todos
los demás, "Otros" incluido, que no recibe palabras. El peso es un z-score. Se
calculan 30 por tópico, solo con z positivo, pero al resultado (`topics.json` y
`keywords_dt`) llegan las 10 primeras, porque `ejecucion.py` llama a
`get_topics()` con su `top_n` por defecto.

- **Sin stopwords**: el vocabulario es el del pipeline, sin sacar ni agregar
  nada. Las palabras de función quedan cerca de 0 porque aparecen en la misma
  proporción en todos los tópicos, y una palabra rara no gana por azar porque el
  z-score divide por su desvío.
- **Por qué no c-TF-IDF** (lo de BERTopic): con la asignación real de un run de
  14 tópicos, sin stopwords ganaban "que, de, la" en todos, aun con BM25, conteo
  por mensaje o raíz del TF. Con pocos grupos, el IDF casi no castiga lo que
  está en todos. El log-odds daba, en el mismo run, "gobierno, presidente, fa,
  lacalle, ministro" o "ómnibus, cutcsa, frecuencias, bondi".
- Un tópico de charla personal puede tener "me, mi, te": no es ruido, es lo que
  lo distingue.
- Solo cuentan palabras de dos letras o más, sin dígitos: los números y las
  etiquetas del preprocesamiento (`etq_num`, `etq_fecha`) no entran.
- Una inferencia vuelve a calcularlas con sus propios mensajes. En el `.pkl`
  quedan las del prompt, porque se guarda antes de asignar.
- Conviene un prompt que no pida palabras clave: no se usan y alargan cada
  respuesta del descubrimiento.

#### Por qué es el método recomendado (exp1)

Se compararon cuatro formas de sacar las palabras clave con Gemma 4 (E4B y E2B)
en exp1.1 y exp1.2, con los prompts del catálogo, que se bajan desde la página
Prompts (ver el README de `lib/prompts_llm`):

| Método | Runs | C_V | NPMI | Diversidad | Similitud entre tópicos |
|---|---|---:|---:|---:|---:|
| Prompt inicial (`topicgpt-en-espanol`): las escribe el LLM | 413-415 | 0,28-0,33 | -0,22 a -0,28 | 0,96-1,00 * | 0,000-0,006 * |
| Copiadas de los mensajes en el descubrimiento | 416-419 | 0,33-0,35 | -0,12 a -0,22 | 0,88-0,95 | 0,016-0,033 |
| **`log_odds`** | 420-423 | **0,43-0,50** | -0,06 a -0,12 | 0,94-0,96 | 0,006-0,013 |
| c-TF-IDF con stopwords, sobre la misma asignación | 424-427 | 0,38-0,45 | -0,06 a -0,10 | 0,70-0,77 | 0,075-0,144 |

\* Con 5 palabras por tópico y no 10, y abstractas ("crítica, social,
descontento"): el 85 a 89 % de los mensajes no tiene ninguna de las de su
tópico, así que la diversidad, la similitud y la concentración no se comparan con los
demás.

- `log_odds` tiene el mejor C_V en las cuatro configuraciones y un NPMI muy
  superior a las dos variantes con LLM. c-TF-IDF gana algo de NPMI, pero repite
  "gente", "uruguay" o "años" en casi todos los tópicos.
- Las palabras copiadas de los mensajes describen mensajes puntuales ("bus es un
  desastre"): entre el 61 y el 80 % de los mensajes quedan mejor cubiertos por
  las palabras de otro tópico (`better_elsewhere`).
- Costo: en CPU (8 núcleos Intel, sin otra corrida en el nodo) la asignación,
  que es más del 90 % del tiempo, tarda unos 82 a 86 s por lote de 20 mensajes
  con E4B y 44 s con E2B, con cualquiera de los tres prompts. El descubrimiento
  sin palabras clave es el más rápido, y el log-odds tarda 1 a 2 s.
- Las palabras de `log_odds` salen de la asignación, así que tienen ventaja en
  `assignment_coverage`, pero no en NPMI ni en C_V, que también lo dan ganador.

Conviene darle la salida de un pipeline de LLM: **"3.1. LLM"** (texto sin
transformar) o **"3.2. LLM"** (con el ruido etiquetado). Con la de bolsa de
palabras entiende mucho peor los mensajes.

### Gemini (`proveedor: gemini`)

`GeminiGenerator` le pide la respuesta a la API de Google (`google-genai`) y la
devuelve como texto, igual que el generador local. **Manda el texto de los
mensajes a Google**, necesita al menos una key y red en cada pedido.

- **Respuesta en JSON forzado** (`response_mime_type`) y **filtros de seguridad
  apagados**: en comentarios de redes bloquean mensajes que no tienen nada de malo.
- **Reintentos**: 5, con espera exponencial, ante errores transitorios (saturación
  503, cuota por minuto 429) y respuestas vacías.
- **Varias keys**: `GEMINI_API_KEY` y, opcionalmente, más en `GEMINI_API_KEYS`,
  separadas por comas. Se usa una hasta que se le agota la cuota diaria y ahí se
  pasa a la siguiente, sin esperar (`llm_gemini_rotar_clave`). La cuota es **por
  proyecto de Google Cloud, no por key**: cada key tiene que ser de un proyecto
  distinto, o no suma nada. El log nombra las keys por su posición ("2/3").
  Al cargar se valida cada key con una consulta de metadatos del modelo (no gasta
  cuota de generación). Las que la API rechaza (401, 403, "API key not valid") se
  reconfirman a los 30 segundos y, si siguen igual, se avisan en el log por su
  posición (`llm_gemini_clave_invalida`, ej. "5/11") y no se usan en ese run. El
  `llm_gemini_listo` informa cuántas quedaron válidas, inválidas y sin validar.
  Solo corta si ninguna es válida o si el modelo no existe. Un error de red o de
  saturación en esa consulta solo avisa (`llm_gemini_validacion_omitida`) y la key
  se usa igual.
- **Key que se invalida durante el run** (401, 403 o "API key not valid", ej. un
  proyecto cancelado): se confirma con un segundo intento a los 30 segundos, por si
  fue un fallo pasajero de Google, y se la descarta (`llm_gemini_rotar_clave` con
  `motivo=invalida`): no vuelve a usarse en ese run y se sigue con las demás. Solo
  corta si todas quedan inválidas, listando sus posiciones.
- **Cuota diaria**: si se agota en todas las keys, el run no se corta: espera y
  vuelve a probarlas cada hora, con un aviso en el log cada 15 minutos
  (`llm_gemini_cuota_latido`). Después de 48 horas así, corta.
- **Pausa entre pedidos** (`pausa_segundos`, 3.5 por defecto, la del nivel
  gratuito), para no pasar la cuota por minuto.
- **Una respuesta vacía o bloqueada** después de los reintentos cuenta como una
  respuesta inválida: el lote se reintenta y lo que siga sin respuesta va a
  "Otros", como con un modelo local. Un error que no es de la respuesta (red,
  modelo inexistente) corta el run.

Los parámetros de carga local (`prompt_format`, `dispositivo`, `precision`,
`trust_remote_code`) no aplican: si la instancia los trae, el log lo avisa
(`llm_parametros_ignorados`).

### Parámetros (`params_mi`)

| Parámetro | Default | Qué hace |
|---|---|---|
| `proveedor` | `huggingface` | `huggingface` (un modelo local) o `gemini` (la API de Google). |
| `model` | obligatorio | Con `huggingface`, el id en HuggingFace Hub, instruct o base. Con `gemini`, el id del modelo de Gemini (ej. `gemini-flash-lite-latest`). |
| `prompt` | obligatorio | Id de un prompt del catálogo. |
| `prompt_format` | `auto` | `chat` (instruct), `completion` (base) o `auto` (ver `llm_hf.py`). Solo con `huggingface`. |
| `pausa_segundos` | 3.5 | Segundos entre pedidos a Gemini. Solo con `gemini`. |
| `num_topics` | 20 | Máximo de tópicos finales (K), sin contar "Otros". |
| `sample_size` | 500 | Mensajes que se leen para descubrir. 0 = todos. |
| `lote_descubrimiento`, `lote_asignacion` | 20 | Mensajes por pedido. 1 = de a uno; 0 = todos en uno. Más grande es más rápido, pero un modelo chico se pierde. |
| `max_chars_per_message` | 500 | Recorte de cada mensaje dentro del prompt. |
| `max_new_tokens` | 2048 | Límite de la respuesta. `None` = el máximo del modelo: Gemini usa el suyo (no se manda el campo) y HuggingFace lo calcula por pedido como contexto menos prompt. |
| `temperature`, `seed` | 0.0, 42 | Determinismo, y la semilla de la muestra. |
| `palabras_clave` | `llm` | `llm` (las del prompt) o `log_odds` (las más distintivas de los mensajes asignados; ver arriba). `log_odds` es el recomendado y el default del schema de la base; el código queda en `llm` para no cambiar las instancias que ya existen. |
| `dispositivo`, `precision`, `hilos`, `trust_remote_code` | `cpu`, `float32`, todos, no | Cómo se carga el modelo en la máquina donde corre (`ConfigCarga`). No van al `.pkl`. Solo con `huggingface`. |

### Costo

Con `topicgpt`, los pedidos al LLM son `sample_size / lote_descubrimiento` + 1 +
`mensajes / lote_asignacion`, más los reintentos. En CPU es lento: como
referencia, Qwen 2.5 de 1,5B tardó unos 14 segundos por lote de 20 mensajes en
un nodo del cluster (8 núcleos). Los pesos ocupan unos 4 GB por cada 1.000
millones de parámetros en `float32`, y la mitad en `bfloat16`.

Con Gemini la cantidad de pedidos es la misma, y el tiempo lo ponen la API y la
pausa entre pedidos, no la máquina. La cuota diaria del nivel gratuito es baja:
un corpus grande puede llevar más de un día, que el run espera solo. Con keys de
varios proyectos (`GEMINI_API_KEYS`) la cuota del día se multiplica.

### Dónde corre

En el orquestador de `orchestrators/processing` (Docker) y en el cluster con
`orchestrators/cluster/cluster_modeling`; los dos llaman a `ejecutar_modelo`. Con un
modelo local usa `torch` y `transformers`, las mismas dependencias de BERTopic
(`requirements-bertopic.txt`); con Gemini, `google-genai`
(`requirements-llm.txt`). Todas se importan adentro de las funciones.

- **Docker:** el modelo local se baja la primera vez y queda en el volumen
  `modelos_cache`. Los gated (Gemma, Llama) necesitan `HF_TOKEN`. Gemini
  necesita `GEMINI_API_KEY` (y `GEMINI_API_KEYS`, si hay más) en el `.env`, que
  compose le pasa al orquestador.
- **Cluster:** el modelo local tiene que estar en el caché de HuggingFace antes
  de lanzar: se lleva desde la PC con `scp` (ver "Los modelos de HuggingFace" en
  `orchestrators/cluster/README.md`). Un modelo de Gemini no va en ese caché.
  `run.sh` carga el `.env` de la raíz del repo (`GEMINI_API_KEY`, `GEMINI_API_KEYS`). El prompt
  viaja completo dentro del YAML que exporta la API.

### Un LLM para descubrir y otro para asignar (`LLM_DOS_MODELOS`)

`LLMDosModelosTopicModel` ([`llm_dos_modelos.py`](llm_dos_modelos.py),
`name_mdl = "LLM_DOS_MODELOS"`) es el mismo `LLMTopicModel` con la estrategia
`topicgpt`, con una sola diferencia: el descubrimiento y la consolidación
(`fit`) los hace un LLM y la asignación (`transform`) otro. Sirve para, por
ejemplo, descubrir con un modelo grande o con Gemini, que entiende mejor los
mensajes, y asignar con uno chico y local, que es más del 90 % del tiempo.

- **Parámetros**: los de la tabla de arriba, salvo `model` y `proveedor`, que
  van uno por fase: `model_descubrimiento` y `proveedor_descubrimiento`,
  `model_asignacion` y `proveedor_asignacion`. Los demás (`lote_asignacion`,
  `prompt_format`, `pausa_segundos`, `max_new_tokens`, la carga...) son
  compartidos. `prompt_format` vale para los modelos de HuggingFace y
  `pausa_segundos` para los de Gemini: solo se avisa que se ignoran si ninguna
  fase usa ese proveedor.
- **Solo `topicgpt`**: un prompt de otra estrategia se rechaza al construir.
- **Memoria**: al terminar `fit` se suelta el LLM de descubrimiento y, si la
  asignación usa otro, se vacía el caché de `llm_hf.py`, así que dos modelos
  locales no conviven en memoria. Si los dos son el mismo, se carga una vez.
- **`.pkl`**: guarda los cuatro parámetros. Una inferencia posterior solo usa
  (y solo carga) el modelo de asignación.
- **Cluster**: si los dos son de HuggingFace, los dos tienen que estar en el
  caché antes de lanzar.

---

## 6. Estructura de Archivos del Módulo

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
    ├── llm.py                   # LLMTopicModel (estilo TopicGPT)
    ├── llm_dos_modelos.py       # LLMDosModelosTopicModel (un LLM por fase)
    ├── llm_estrategias/         # Qué pedidos se le hacen al LLM y en qué orden
    ├── llm_hf.py                # Carga y generación con un modelo de HuggingFace
    └── registro.py              # name_mdl -> clase
```

---

## 7. Estado Actual

1. **Modelos:** BTM (`btm.py`, con `bitermplus`), BDP (`bdp.py`, Proceso de Dirichlet sobre biterms), BERTopic (`bertopic_model.py`, con embeddings precalculados), LDA (`lda.py`, con `scikit-learn`, operando con `unidad = "hilo"`), GSDMM (`gsdmm.py`, implementación propia en numpy, validada contra la de los autores), ETM (`etm.py`, con PyTorch; embeddings de palabras aprendidos junto con el modelo, de un skip-gram sobre el corpus o de un archivo pre-entrenado) y LLM (`llm.py`, ver sección 5).
2. **Ejecución:** `ejecutar_modelo` corre cualquier modelo del registro igual en el orquestador local (`orchestrators/processing`) y en el cluster ([`orchestrators/cluster/cluster_modeling`](../../../orchestrators/cluster/cluster_modeling/README.md)). Entrena o infiere, y guarda y carga el modelo entrenado.
3. **`models/llm.py`:** `LLMTopicModel` con cualquier modelo de HuggingFace. Probado con un LLM simulado y con corridas reales de Qwen 2.5 de 1,5B, en Docker y en el cluster.
4. **Persistencia en BD:** `crud.guardar_resultado_modelo` guarda tópicos (`dynamic_topics`, con palabras clave, índice y, en los LLM, descripción), asignaciones por mensaje (`message_dt`) y asignaciones por hilo (`thread_dt`), tanto cuando el modelo opera por `"mensaje"` como cuando opera por `"hilo"`. La usan el orquestador y el importador de resultados del cluster.
