# Modelos de Tópicos (`nlp_processor.models`)

Este módulo contiene las implementaciones de los algoritmos de Topic Modeling utilizados en **uy-social-topic-modeling**.

> **Nota para Agentes IA y Desarrolladores:**  
> Este documento resume las decisiones de arquitectura, diseño y contratos acordados para este módulo. Toda implementación nueva debe alinearse con los principios aquí descritos.

---

## 1. Principio Fundamental: Librería Matemática Pura

`nlp_processor` (y en particular `models`) está diseñado como una **librería matemática/algorítmica pura**, análoga a bibliotecas como *scikit-learn* o *Gensim*.

- **Cero acoplamiento con la Base de Datos:** Este módulo **NO** importa SQLAlchemy, sesiones, modelos de base de datos ni realiza consultas SQL.
- **Entrada y Salida en Memoria:** Opera exclusivamente con estructuras de datos estándar de Python y librerías científicas (`list[str]`, `numpy.ndarray`, `pandas.DataFrame`, `dict`).
- **Orquestación Externa:** El ciclo completo de vida (leer mensajes limpios de la BD, filtrar por snapshot/fechas, invocar al modelo y persistir los resultados en `dynamic_topics`, `message_dt` y `thread_dt`) es responsabilidad exclusiva del orquestador en `backend/orchestrators/processing/` a través de funciones CRUD en `backend/lib/db_manager/crud.py`.

---

## 2. Decisiones de Diseño Clave

### A. Sin Factory innecesaria (Idiomatic Library Style)
Se descartó el uso de un `model_factory.py` dentro de la librería. Las clases de modelos se exportan directamente desde `models/`. El orquestador de procesamiento es quien mapea el string del catálogo de BD (`model.name_mdl`, ej. `"BTM"`) hacia la clase correspondiente mediante un simple diccionario de registro (*registry*).

### B. Contrato Estándar (`BaseTopicModel`)
Todos los modelos deben heredar de [`BaseTopicModel`](base.py) e implementar:
- `fit(texts, ids=None, **kwargs)`: Entrena el modelo sobre una secuencia de textos limpios.
- `transform(texts, ids=None, **kwargs)`: Infiere la asignación de tópicos. Devuelve `Any`, pero quien lo consume solo entiende dos formas (ver [`resultado.py`](../resultado.py)): una matriz `(n_docs, n_topics)`, de la que se toma el tópico más probable de cada fila (BTM, LDA, ETM), o un `Asignaciones` con un tópico y un score por documento (BERTopic, GSDMM). Cualquiera de las dos alcanza; un modelo nuevo no exige tocar nada más.
- `fit_transform(texts, ids=None, **kwargs)`: Ajusta e infiere sobre el mismo conjunto.
- `get_topics(top_n=10)`: Retorna una lista de diccionarios con `topic_id` (el índice que usa `transform`, puede ser -1) y `words` (pares palabra, peso). Opcionalmente `name` (nombre legible) e `is_outlier` (`True` para el grupo sin tópico, solo como marca).

Además de la interfaz abstracta, `ejecutar_modelo` ([`ejecucion.py`](../ejecucion.py)) espera tres convenciones: el constructor acepta `log=`, y la clase tiene `save(ruta)` y el método de clase `load(ruta, log=None)`. Y dos opcionales: `REQUIERE_EMBEDDINGS = True` si `fit`/`transform` necesitan `embeddings=` (los calcula `ejecutar_modelo`), y `EXTENSION_ARTEFACTO` (`".pkl"` por defecto; `""` si el modelo se guarda en un directorio).

### C. Preservación de IDs (`ids: Sequence[int]`)
- Para evitar problemas de desalineamiento de índices con los `id_m` de MariaDB (especialmente cuando documentos sin palabras/biterms suficientes son descartados o reciben probabilidad nula), los métodos reciben opcionalmente los identificadores originales.

### D. Separación de Preprocesamiento
- El modelo **asume que los textos ya llegan limpios y normalizados** desde el orquestador. El modelo no ejecuta limpieza de expresiones regulares, URLs o stopwords generales en crudo (salvo el control de vocabulario interno como `min_df`/`max_features` del vectorizador).

### E. Serialización de Artefactos de Modelo
- Los modelos entrenados se serializan y se guardan en disco mediante `ejecutar_modelo`: BTM con `pickle` (`modelo_{id_mi}.pkl`), BERTopic con safetensors en un directorio (`modelo_{id_mi}/`). Un pickle solo se carga bien con las mismas versiones de Python y de las dependencias con las que se guardó: si un modelo se entrena en un entorno (el cluster) y se carga en otro (el orquestador local), los `requirements` tienen que coincidir. Esto permite que posteriores corridas de inferencia sobre la misma instancia de modelo puedan cargar el estado entrenado y clasificar textos de manera consistente, sin necesidad de re-entrenar.

---

## 3. Biterm Topic Model (BTM) con `bitermplus`

### ¿Por qué BTM?
En redes sociales y foros (comentarios de YouTube, posts breves), los documentos son muy cortos. Modelos tradicionales como LDA sufren de *sparsity* severa porque asumen co-ocurrencia rica dentro de cada documento. 

BTM resuelve esto modelando la co-ocurrencia de pares de palabras (**biterms**) agregados a nivel de **todo el corpus global**, generando tópicos consistentes en textos breves.

### Consideraciones técnicas para BTM:
1. **Librería base:** Se utiliza `bitermplus` (backend optimizado en C++ / Cython).
2. **Textos con menos de 2 palabras:** Un texto de longitud menor a 2 genera 0 biterms ($\binom{1}{2} = 0$). `BTMModel` debe manejar estos casos sin lanzar excepciones fatales ni desfasar los `id_m`.
3. **Dependencias Docker:** La imagen de `orchestrators/processing` requiere compiladores C++ (`gcc`, `g++`) si no se encuentra un wheel binario precompilado para la versión de Python del contenedor.

---

## 4. LLM Topic Model (estilo TopicGPT)

`LLMTopicModel` (`name_mdl = "LLM"`) no estima distribuciones de palabras: le
pide a un LLM de HuggingFace que **lea los mensajes, proponga tópicos y
clasifique cada mensaje**. Cumple `BaseTopicModel`, así que el orquestador lo
entrena, lo guarda en `.pkl` y persiste sus resultados igual que a BTM.

Tres cosas se eligen por separado, porque son lo que se experimenta:

- **Qué se le dice**: el prompt, un archivo del catálogo de
  [`lib/prompts_llm`](../../prompts_llm/README.md), con la consigna y de 0 a N
  ejemplos de cada fase.
- **Con qué forma**: la estrategia del prompt (`llm_estrategias/`), que decide
  qué pedidos se hacen y en qué orden.
- **De a cuánto**: `lote_descubrimiento`, `lote_asignacion` y `sample_size`.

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
| Palabras de `get_topics()` | Las más probables, con su peso | Las **escribe el LLM**, todas con peso 1.0; alguna puede no estar en el corpus (importa para las métricas de coherencia) |
| Determinismo | Con `seed`, sí | Con `temperature=0`, casi |

Conviene darle la salida del pipeline **"3. LLM"** (texto sin transformar): con
la de bolsa de palabras entiende mucho peor los mensajes.

### Parámetros (`params_mi`)

| Parámetro | Default | Qué hace |
|---|---|---|
| `model` | obligatorio | Id del modelo en HuggingFace Hub, instruct o base. |
| `prompt` | obligatorio | Id de un prompt del catálogo. |
| `prompt_format` | `auto` | `chat` (instruct), `completion` (base) o `auto` (ver `llm_hf.py`). |
| `num_topics` | 20 | Máximo de tópicos finales (K), sin contar "Otros". |
| `sample_size` | 500 | Mensajes que se leen para descubrir. 0 = todos. |
| `lote_descubrimiento`, `lote_asignacion` | 20 | Mensajes por pedido. 1 = de a uno; 0 = todos en uno. Más grande es más rápido, pero un modelo chico se pierde. |
| `max_chars_per_message` | 500 | Recorte de cada mensaje dentro del prompt. |
| `max_new_tokens` | 2048 | Límite de la respuesta. |
| `temperature`, `seed` | 0.0, 42 | Determinismo, y la semilla de la muestra. |
| `dispositivo`, `precision`, `hilos`, `trust_remote_code` | `cpu`, `float32`, todos, no | Cómo se carga el modelo en la máquina donde corre (`ConfigCarga`). No van al `.pkl`. |

### Costo

Con `topicgpt`, los pedidos al LLM son `sample_size / lote_descubrimiento` + 1 +
`mensajes / lote_asignacion`, más los reintentos. En CPU es lento: como
referencia, Qwen 2.5 de 1,5B tardó unos 14 segundos por lote de 20 mensajes en
un nodo del cluster (8 núcleos). Los pesos ocupan unos 4 GB por cada 1.000
millones de parámetros en `float32`, y la mitad en `bfloat16`.

### Dónde corre

En el orquestador de `orchestrators/processing` (Docker) y en el cluster con
`orchestrators/modeling_standalone`; los dos llaman a `ejecutar_modelo`. Usa
`torch` y `transformers`, las mismas dependencias de BERTopic
(`requirements-bertopic.txt`), importadas adentro de las funciones.

- **Docker:** el modelo se baja la primera vez y queda en el volumen
  `modelos_cache`. Los gated (Gemma, Llama) necesitan `HF_TOKEN`.
- **Cluster:** los nodos no tienen red, así que el modelo tiene que estar en el
  caché antes de lanzar. Lo revisa y lo baja `cluster/preparar_modelos.sh` (ver
  `orchestrators/cluster/README.md`). El prompt viaja completo dentro del YAML
  que exporta la API.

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
    ├── base.py                  # Interfaz abstracta BaseTopicModel
    ├── bertopic_model.py        # Implementación de BERTopicModel (ver ../README.md)
    ├── btm.py                   # Implementación de BTMModel (bitermplus)
    ├── llm.py                   # LLMTopicModel (estilo TopicGPT)
    ├── llm_estrategias/         # Qué pedidos se le hacen al LLM y en qué orden
    ├── llm_hf.py                # Carga y generación con un modelo de HuggingFace
    └── registro.py              # name_mdl -> clase
```

---

## 6. Estado Actual

1. **Modelos:** BTM (`btm.py`, con `bitermplus`), BERTopic (`bertopic_model.py`, con embeddings precalculados) y LLM (`llm.py`, ver sección 4).
2. **Ejecución:** `ejecutar_modelo` corre cualquier modelo del registro igual en el orquestador local (`orchestrators/processing`) y en el cluster (`orchestrators/modeling_standalone`). Entrena o infiere, y guarda y carga el modelo entrenado.
3. **`models/llm.py`:** `LLMTopicModel` con cualquier modelo de HuggingFace. Probado con un LLM simulado y con corridas reales de Qwen 2.5 de 1,5B, en Docker y en el cluster.
4. **Persistencia en BD:** `crud.guardar_resultado_modelo` guarda tópicos (`dynamic_topics`, con palabras clave e índice), asignaciones por mensaje (`message_dt`) y, si la instancia lo pide, por hilo (`thread_dt`). La usan el orquestador y el importador de resultados del cluster.
