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

## 3. Biterm Topic Model (BTM) y Biterm Dirichlet Process (BDP)

### ¿Por qué modelos basados en Biterms?
En redes sociales y foros (comentarios de YouTube, posts breves), los documentos son muy cortos. Modelos tradicionales como LDA sufren de *sparsity* severa porque asumen co-ocurrencia rica dentro de cada documento. 

Tanto **BTM** como **BDP** resuelven esto modelando la co-ocurrencia de pares de palabras (**biterms**) agregados a nivel de **todo el corpus global**, generando tópicos consistentes en textos breves:
- **BTM (`btm.py`)**: Paramétrico, exige especificar la cantidad de tópicos `num_topics` ($K$) de antemano mediante un prior Dirichlet simétrico.
- **BDP (`bdp.py`)**: No paramétrico, reemplaza el prior fijo por un **Proceso de Dirichlet** (*Chinese Restaurant Process* en un muestreador de Gibbs colapsado acelerado con `numba`), descubriendo dinámicamente la cantidad de tópicos según el parámetro de concentración `alpha` y podando micro-tópicos residuales mediante `min_biterms`.

### Consideraciones técnicas para BTM y BDP:
1. **Extracción de biterms:** Ambos modelos utilizan las utilidades de `bitermplus` (`get_words_freqs`, `get_vectorized_docs`, `get_biterms`) para garantizar consistencia exacta en el vocabulario y en los pares de palabras.
2. **Textos con menos de 2 palabras:** Un texto de longitud menor a 2 genera 0 biterms ($\binom{1}{2} = 0$). `BTMModel` y `BDPModel` manejan estos casos sin lanzar excepciones fatales ni desfasar los `id_m`.
3. **Dependencias Docker:** La imagen de `orchestrators/processing` requiere compiladores C++ (`gcc`, `g++`) si no se encuentra un wheel binario precompilado de `bitermplus` para la versión de Python del contenedor.

---

## 4. Estructura de Archivos del Módulo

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
    ├── bdp.py                   # Implementación de BDPModel (Biterm Dirichlet Process)
    ├── bertopic_model.py        # Implementación de BERTopicModel (ver ../README.md)
    ├── btm.py                   # Implementación de BTMModel (bitermplus)
    └── registro.py              # name_mdl -> clase
```

---

## 5. Estado Actual

1. **Modelos:** BTM (`btm.py`, con `bitermplus`), BDP (`bdp.py`, Proceso de Dirichlet sobre biterms) y BERTopic (`bertopic_model.py`, con embeddings precalculados).
2. **Ejecución:** `ejecutar_modelo` corre cualquier modelo del registro igual en el orquestador local (`orchestrators/processing`) y en el cluster ([`orchestrators/modeling_standalone`](../../../orchestrators/modeling_standalone/README.md)). Entrena o infiere, y guarda y carga el modelo entrenado.
3. **Persistencia en BD:** `crud.guardar_resultado_modelo` guarda tópicos (`dynamic_topics`, con palabras clave e índice), asignaciones por mensaje (`message_dt`) y, si la instancia lo pide, por hilo (`thread_dt`). La usan el orquestador y el importador de resultados del cluster.
