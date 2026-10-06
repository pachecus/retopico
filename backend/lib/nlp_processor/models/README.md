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

`LLMTopicModel` (`name_mdl = "LLM"`) no estima distribuciones de palabras:
le pide a un LLM que **lea los mensajes, proponga tópicos y clasifique cada
mensaje** en uno de ellos. Está adaptado de *TopicGPT* (Pham et al., NAACL
2024). Cumple `BaseTopicModel`, así que el orquestador lo entrena, lo guarda
en `.pkl` y persiste sus resultados igual que a BTM, sin cambios.

### Qué hace, paso a paso

```
fit(texts)                                              transform(texts)
──────────────────────────────────────────────────      ─────────────────────────────
1. Descubrimiento           2. Consolidación            3. Asignación
muestra de sample_size      todos los candidatos        cada mensaje -> uno de los
mensajes, en lotes de       con su frecuencia ->        K tópicos o "Otros", en
batch_size. En cada lote    como máximo num_topics      lotes de batch_size
el LLM reusa un tópico      tópicos finales, con        mensajes por pedido
ya visto o propone uno      nombre, descripción y
nuevo (se cuenta en         palabras clave
cuántos lotes aparece)
```

1. **Descubrimiento.** Se elige al azar (con `seed`) una muestra de
   `sample_size` mensajes y se le pasa al LLM de a `batch_size`, junto con
   los tópicos encontrados hasta ese momento (los 100 más frecuentes). El
   prompt le pide tópicos generales ("Fútbol uruguayo", no "El gol de Suárez
   del domingo") y que ignore mensajes sin contenido (saludos, risas).
2. **Consolidación.** Un único pedido con todos los candidatos y en cuántos
   lotes apareció cada uno. El LLM une los que tratan del mismo tema, descarta
   los muy específicos y devuelve como máximo `num_topics` tópicos, cada uno
   con nombre, descripción de una oración y 5 a 10 palabras clave. Si la
   respuesta no es válida se reintenta una vez; si vuelve a fallar, el run
   termina en ERROR.
3. **Asignación.** El LLM recibe la lista numerada de tópicos (más el
   `0. Otros`) y un lote de mensajes numerados, y devuelve
   `{"n° de mensaje": n° de tópico}`. Los mensajes que no devuelve se
   reintentan una vez; si siguen sin respuesta van a "Otros" y se cuentan en
   el evento `llm_assign_failed_docs` del log. Los mensajes vacíos van
   directo a "Otros", sin gastar un pedido.

Lo que queda guardado en el `.pkl` es la configuración y la **lista de
tópicos** (no el LLM): un run de inferencia posterior clasifica con esa misma
lista, sin volver a descubrir tópicos.

### Qué devuelve (y en qué se diferencia de BTM)

| | BTM | LLM |
|---|---|---|
| `transform()` | Matriz de probabilidades $P(z \mid d)$ | Matriz **one-hot**: cada mensaje tiene un único tópico, con probabilidad 1.0 |
| Cantidad de tópicos | Exactamente `num_topics` | **Como máximo** `num_topics`, **más "Otros"** en la última columna |
| Palabras de `get_topics()` | Las más probables del tópico, con su peso | Palabras clave que **escribe el LLM**, todas con peso 1.0. Alguna puede no aparecer textualmente en el corpus (importa para métricas de coherencia) |
| Extras en `get_topics()` | — | `name` y `description` de cada tópico |
| Determinismo | Con `seed`, sí | Con `temperature=0` casi; una API puede variar entre corridas |

> `crud.guardar_topicos` arma `name_dt` pegando las palabras de `words`, así
> que hoy el nombre que da el LLM ("Política y elecciones") **no se guarda**
> en `dynamic_topics`, sólo sus palabras clave. Guardarlo requiere que
> `guardar_topicos` use `t.get("name")` cuando venga (cambio en
> `db_manager`, pendiente).

### Qué entrada le conviene

El LLM entiende oraciones: conviene darle la salida del pipeline **"3. LLM"**
(texto casi crudo, sólo `identity`). Con la salida del pipeline de bolsa de
palabras (lematizada, sin stopwords ni puntuación) entiende mucho peor los
mensajes.

### Parámetros (`params_mi`)

| Parámetro | Default | Qué hace |
|---|---|---|
| `provider` | obligatorio | `"transformers"` (modelo local) o `"gemini"` (API de Google). |
| `model` | obligatorio | Id del modelo: de HuggingFace Hub con `"transformers"` (`"google/gemma-3-1b-it"`, `"Qwen/Qwen2.5-1.5B-Instruct"`, `"BSC-LT/salamandra-2b-instruct"`) o de la API con `"gemini"` (`"gemini-2.5-flash-lite"`). |
| `num_topics` | 20 | Máximo de tópicos finales (K), sin contar "Otros". |
| `sample_size` | 500 | Mensajes que se leen para descubrir tópicos. |
| `batch_size` | 20 | Mensajes por pedido, en descubrimiento y asignación. Más grande = menos pedidos (más rápido), pero prompts más largos y más riesgo de que el LLM se saltee mensajes. |
| `max_chars_per_message` | 500 | Cada mensaje se recorta a este largo dentro del prompt. |
| `max_new_tokens` | 2048 | Límite de la respuesta. La más larga es la consolidación. |
| `temperature` | 0.0 | 0 = lo más determinista posible. |
| `seed` | 42 | Semilla para elegir la muestra de descubrimiento. |
| `disable_thinking` | true | Sólo `"gemini"`: desactiva el razonamiento (si no, puede gastar los tokens de salida y devolver vacío). |
| `retries` | 5 | Sólo `"gemini"`: intentos ante errores transitorios (429, 5xx). |

### Costo y tiempo

- **Cantidad de pedidos al LLM:** `sample_size / batch_size` (descubrimiento)
  \+ 1 (consolidación) + `mensajes / batch_size` (asignación), más los
  reintentos. Con los defaults y 6000 mensajes: 25 + 1 + 300 ≈ 326 pedidos.
  Mandar 20 mensajes por pedido, y no uno, es lo que lo hace viable: como
  referencia, normalizar texto con Gemma 3 1B en CPU, de a un mensaje por
  pedido, tardó ~8 s por mensaje (run 25).
- **`"gemini"`:** cada mensaje **sale hacia los servidores de Google**, tiene
  costo y límites de pedidos por minuto/día. Confirmar con el equipo antes de
  correrlo sobre el corpus real. Necesita `GEMINI_API_KEY` y salida a
  internet.
- **`"transformers"`:** descarga el modelo la primera vez (de cientos de MB a
  varios GB) y en CPU es lento. Gemma es gated: necesita `HF_TOKEN` de una
  cuenta que haya aceptado la licencia. Un modelo de 1,5B en float32 ocupa
  ~6 GB de RAM.

### Dependencias

`numpy` (ya está en `requirements.txt`), `torch` y `transformers`. Las dos
últimas son las mismas que usa BERTopic y están en
`lib/nlp_processor/requirements-bertopic.txt`, que se instala siempre en la
imagen de `orchestrators/processing` y en el cluster
(`modeling_standalone/run.sh --setup`). Se importan adentro de las funciones:
`import lib.nlp_processor` funciona sin ellas.

### Dónde corre

Como cualquier modelo: en el orquestador de `orchestrators/processing`
(Docker, contra la base) y en el cluster con `orchestrators/modeling_standalone`.
Los dos llaman a `ejecutar_modelo`.

- **Docker:** el modelo de HuggingFace se baja la primera vez que se usa y queda
  en el volumen `modelos_cache`. Para no bajar varios GB en medio de un run, se
  puede bajar antes:

  ```bash
  docker compose exec processing_orchestrator python -c \
    "from huggingface_hub import snapshot_download; snapshot_download('Qwen/Qwen2.5-1.5B-Instruct')"
  ```

  Con `HF_HUB_OFFLINE=1` en el `.env`, un modelo que no está en el caché falla
  enseguida en vez de bajarse. Los gated (Gemma, Llama) necesitan `HF_TOKEN`.
- **Cluster:** los nodos no tienen red, así que el modelo se baja antes desde el
  login. `cluster/lanzar.sh` lo revisa y da el comando si falta, y acepta
  `MEM_MODELO` para los modelos grandes (ver `orchestrators/cluster/README.md`).
  El prompt viaja completo dentro del YAML que exporta la API.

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
    ├── llm_hf.py                # Carga y generación con un modelo de HuggingFace
    └── registro.py              # name_mdl -> clase
```

---

## 6. Estado Actual

1. **Modelos:** BTM (`btm.py`, con `bitermplus`), BERTopic (`bertopic_model.py`, con embeddings precalculados) y LLM (`llm.py`, ver sección 4).
2. **Ejecución:** `ejecutar_modelo` corre cualquier modelo del registro igual en el orquestador local (`orchestrators/processing`) y en el cluster (`orchestrators/modeling_standalone`). Entrena o infiere, y guarda y carga el modelo entrenado.
3. **`models/llm.py`:** `LLMTopicModel` con proveedores local (`transformers`) y Gemini (API). Probado con un LLM simulado (flujo completo, respuestas malformadas, reintentos, "Otros", guardado y carga); falta una corrida real con Gemma o Gemini.
4. **Persistencia en BD:** `crud.guardar_resultado_modelo` guarda tópicos (`dynamic_topics`, con palabras clave e índice), asignaciones por mensaje (`message_dt`) y, si la instancia lo pide, por hilo (`thread_dt`). La usan el orquestador y el importador de resultados del cluster.
