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
- `transform(texts, ids=None, **kwargs)`: Infiere la matriz documento-tópico $P(z \mid d)$.
- `fit_transform(texts, ids=None, **kwargs)`: Ajusta e infiere sobre el mismo conjunto.
- `get_topics(top_n=10)`: Retorna el vocabulario representativo y pesos $P(w \mid z)$ por tópico.

### C. Preservación de IDs (`ids: Sequence[int]`)
- Para evitar problemas de desalineamiento de índices con los `id_m` de MariaDB (especialmente cuando documentos sin palabras/biterms suficientes son descartados o reciben probabilidad nula), los métodos reciben opcionalmente los identificadores originales.

### D. Separación de Preprocesamiento
- El modelo **asume que los textos ya llegan limpios y normalizados** desde el orquestador. El modelo no ejecuta limpieza de expresiones regulares, URLs o stopwords generales en crudo (salvo el control de vocabulario interno como `min_df`/`max_features` del vectorizador).

### E. Serialización de Artefactos de Modelo
- Los modelos entrenados se serializan (vía `pickle` o similar) y se guardan en disco (ej. `modelo_{id_mi}.pkl`) por el orquestador. Esto permite que posteriores corridas de inferencia sobre la misma instancia de modelo puedan cargar el estado entrenado y clasificar textos de manera consistente, sin necesidad de re-entrenar.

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

## 4. Estructura de Archivos del Módulo

```
backend/lib/nlp_processor/
├── __init__.py                  # Exporta BaseTopicModel y BTMModel
├── preprocessing/               # Módulo de preprocesamiento (en desarrollo)
│   └── __init__.py
├── evaluation/                  # Métricas de coherencia y evaluación (en desarrollo)
│   └── __init__.py
└── models/
    ├── __init__.py              # Exporta BaseTopicModel y BTMModel
    ├── README.md                # Este documento de contexto
    ├── base.py                  # Interfaz abstracta BaseTopicModel
    └── btm.py                   # Implementación de BTMModel (bitermplus)
```

---

## 5. Estado Actual

1. **`models/btm.py` Implementado:** Integración completa de `bitermplus.BTMClassifier` con manejo de documentos cortos.
2. **Conexión en el Orquestador:** Completada en `backend/orchestrators/processing/main.py`. El ciclo de vida de Entrenamiento e Inferencia está operativo, incluyendo la carga y guardado de modelos `.pkl`.
3. **Persistencia en BD:** Implementadas en `crud.py` las funciones de inserción por lotes para `dynamic_topics`, `message_dt` y `thread_dt`, asegurando consistencia matemática e integridad de la base de datos.
