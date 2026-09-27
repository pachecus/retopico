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
- **`LLMTopicModel`**: Tópicos descubiertos y asignados por un LLM (estilo TopicGPT), local o vía la API de Gemini. Qué hace y cómo configurarlo: `models/README.md`, sección 4.
- **`obtener_clase`**: Función para instanciar dinámicamente un modelo dado su nombre registrado.
- **`MODELOS`**: Diccionario de registro de clases de modelos disponibles.

*(Nota: Todo lo relacionado a los pipelines de limpieza de texto está en su propia librería y documentado en `backend/lib/preprocessing/README.md`)*.

## Registro de Modelos

Se deja una serie de inserts para agregar los modelos base a la BD:

- **BTM** (Biterm Topic Model).

```sql
INSERT INTO model (name_mdl, params_mdl, desc_mdl, trainable_mdl)
VALUES (
    'BTM',
    '{"type": "object", "properties": {"num_topics": {"type": "integer", "title": "Cantidad de Tópicos (K)", "description": "Número de tópicos a extraer del corpus.", "default": 20, "minimum": 1, "nullable": false}, "alpha": {"type": "number", "title": "Alpha (Prior de Tópicos)", "description": "Hiperparámetro de Dirichlet para la distribución tópico-documento.", "minimum": 0.0, "nullable": true}, "beta": {"type": "number", "title": "Beta (Prior de Palabras)", "description": "Hiperparámetro de Dirichlet para la distribución palabra-tópico.", "default": 0.01, "minimum": 0.0, "nullable": false}, "iterations": {"type": "integer", "title": "Iteraciones del Muestreo (Gibbs)", "description": "Número de iteraciones de Gibbs Sampling.", "default": 1000, "minimum": 1, "nullable": false}, "top_words_m": {"type": "integer", "title": "Top Words (M)", "description": "Número de palabras top por tópico para cálculos internos de bitermplus.", "default": 20, "minimum": 1, "nullable": false}, "seed": {"type": "integer", "title": "Semilla Random", "description": "Semilla aleatoria para reproducibilidad.", "default": 42, "nullable": true}}, "required": ["num_topics", "beta", "iterations", "top_words_m"]}',
    'Biterm Topic Model - Optimizado para inferencia en textos cortos',
    1
);
```

- **LLM** (tópicos descubiertos y asignados por un LLM, estilo TopicGPT; ver `models/README.md`, sección 4). No es entrenable en el sentido de BTM (no ajusta pesos), pero sí tiene una fase `fit` que descubre la lista de tópicos y la guarda en el `.pkl`, por eso `trainable_mdl` va en 1.

```sql
INSERT INTO model (name_mdl, params_mdl, desc_mdl, trainable_mdl)
VALUES (
    'LLM',
    '{"type": "object", "properties": {"provider": {"type": "string", "title": "Proveedor", "description": "transformers: modelo local (HuggingFace). gemini: API de Google (manda los mensajes a Google, necesita GEMINI_API_KEY).", "enum": ["transformers", "gemini"], "default": "transformers", "nullable": false}, "model": {"type": "string", "title": "Modelo", "description": "Id del modelo: de HuggingFace Hub con transformers (ej. google/gemma-3-1b-it) o de la API con gemini (ej. gemini-2.5-flash-lite).", "default": "google/gemma-3-1b-it", "nullable": false}, "num_topics": {"type": "integer", "title": "Cantidad máxima de tópicos (K)", "description": "Máximo de tópicos finales, sin contar ''Otros''. El LLM puede devolver menos.", "default": 20, "minimum": 1, "nullable": false}, "sample_size": {"type": "integer", "title": "Muestra de descubrimiento", "description": "Mensajes que lee el LLM para proponer tópicos.", "default": 500, "minimum": 1, "nullable": false}, "batch_size": {"type": "integer", "title": "Mensajes por pedido", "description": "Mensajes que se mandan juntos en cada pedido al LLM (descubrimiento y asignación).", "default": 20, "minimum": 1, "nullable": false}, "max_chars_per_message": {"type": "integer", "title": "Largo máximo por mensaje", "description": "Cada mensaje se recorta a esta cantidad de caracteres dentro del prompt.", "default": 500, "minimum": 1, "nullable": false}, "max_new_tokens": {"type": "integer", "title": "Tokens máximos de respuesta", "description": "Límite de la respuesta del LLM; la consolidación de tópicos es la más larga.", "default": 2048, "minimum": 1, "nullable": false}, "temperature": {"type": "number", "title": "Temperatura", "description": "0 = lo más determinista posible.", "default": 0.0, "minimum": 0.0, "nullable": false}, "seed": {"type": "integer", "title": "Semilla Random", "description": "Semilla para elegir la muestra de descubrimiento.", "default": 42, "nullable": true}, "disable_thinking": {"type": "boolean", "title": "Sin razonamiento (Gemini)", "description": "Sólo gemini: desactiva el razonamiento para que no gaste los tokens de salida.", "default": true, "nullable": false}, "retries": {"type": "integer", "title": "Reintentos (Gemini)", "description": "Sólo gemini: intentos ante errores transitorios (429, 5xx).", "default": 5, "minimum": 1, "nullable": false}}, "required": ["provider", "model", "num_topics", "sample_size", "batch_size"]}',
    'Tópicos descubiertos y asignados por un LLM (estilo TopicGPT): local con transformers o Gemini por API',
    1
);
```
