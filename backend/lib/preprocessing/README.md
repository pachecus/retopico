# lib/preprocessing

Procesamiento de lenguaje natural: limpieza, embeddings y tópicos. Esta
librería arranca por la limpieza de texto (embeddings y generación de
tópicos todavía no tienen módulo propio).

No depende de la base de datos ni de sesiones de SQLAlchemy: los pasos son
funciones puras `(text: str, params: dict) -> str`, así se pueden testear
con una lista armada a mano, sin levantar una conexión. El puente hacia la
base (`from_db_steps`) es la única función que sabe leer filas del catálogo.

## API pública

| Función | Firma | Uso |
|---|---|---|
| `apply` | `apply(text: str, steps: list[tuple[str, dict]]) -> str` | Aplica una lista ya resuelta de pasos, en orden, sobre un texto. |
| `from_db_steps` | `from_db_steps(db_steps) -> list[tuple[str, dict]]` | Convierte filas de `crud.obtener_pipeline_con_pasos` (ordenadas por `order_ps`) a la lista que espera `apply`. |
| `available` | `available() -> list[str]` | Claves de pasos registrados en código. Útil para un log o un chequeo de arranque. |
| `get` | `get(key: str) -> Step` | Función registrada para una clave puntual. |

```python
from preprocessing import apply, from_db_steps

pipeline, db_steps = crud.obtener_pipeline_con_pasos(session, run.id_pp)
steps = from_db_steps(db_steps)
texto_limpio = apply(mensaje.message_m, steps)
```

## Arquitectura

- **`pipeline.py`** — encadena pasos ya resueltos (`apply`) y traduce filas
  del catálogo a esa lista (`from_db_steps`).
- **`steps/__init__.py`** — registro de pasos. El decorador `@step("clave")`
  inscribe una función al importarse su módulo; `get`/`available` consultan
  ese registro.
- **`steps/*.py`** — un archivo por paso, cada uno con su propio `@step(...)`.
- **`hardware/`** — datos estáticos que los pasos leen en tiempo de
  ejecución (listas de stopwords, diccionario de referencia). No es código,
  así que no participa de la traducción de nombres de función.

### Por qué la clave de registro no es `name_p`

La clave con la que un paso se registra en código (`@step("clean_noise")`,
por ejemplo) es un identificador fijo, distinto de `name_p` (el nombre que
se ve en el catálogo desde el frontend, editable por un usuario). `params_p`
conecta ambos mundos con la clave `"modulo"`:

```json
{"modulo": "clean_noise", "quitar_urls": true}
```

Esto permite renombrar una fila del catálogo sin romper el dispatch, y que
dos versiones de un mismo paso (`version_p` distinto) compartan
implementación si sólo cambió la configuración.

## Catálogo de pasos disponibles

| Clave (`params_p.modulo`) | Qué hace | Parámetros |
|---|---|---|
| `identity` | No transforma el texto. Sirve de plantilla y para probar el encadenado. | Ninguno. |
| `clean_noise` | Saca URLs, menciones, fechas/horas, dígitos, hashtags, emojis y puntuación; opcionalmente pasa a minúsculas. | Ver detalle abajo. |
| `delete_stopwords` | Saca stopwords según una lista en `hardware/`. | `archivo` (obligatorio): `"spanish.txt"` o `"english.txt"`. |
| `normalize_orthography` | Corrige ortografía palabra por palabra. | `libreria` (obligatorio): `"spellchecker"` o `"autocorrect"`. `idioma` (default `"es"`). `distancia` (sólo `"spellchecker"`, 1 o 2, default 2): con 1 es unas 50 veces más rápido. |
| `dictionary_filter` | Placeholder, todavía no implementado (se comporta como `identity`). | Ninguno por ahora. |
| `lemmatize` | Lleva cada palabra a su forma de diccionario ("corriendo" -> "correr"). No toca las etiquetas de `clean_noise` (tokens con `_`). | `libreria` (obligatorio): `"spacy"`, `"simplemma"` o `"stanza"`. `idioma` (default `"es"`). `modelo_spacy` (sólo con `"spacy"`, default `"es_core_news_sm"`). |
| `expand_slang` | "Descomprime" jergas/abreviaturas a su forma estándar ("xq" -> "porque"), con el mismo mecanismo que `delete_stopwords` pero reemplazando en vez de sacando. | `archivo` (obligatorio): nombre de un CSV `jerga,expansion` en `hardware/` (por ahora `"jergas_es.csv"`). |
| `llm_process` | Pasa el texto por un LLM instruction-tuned local (`transformers`) según una instrucción libre. | `modelo` (obligatorio): id de HuggingFace Hub. `prompt` (obligatorio): template con `{texto}`. `max_new_tokens` (default 128), `temperatura` (default 0.0). |
| `gemma_local` | Igual que `llm_process` pero con Gemma (modelos abiertos de Google), local. Gemma es gated: necesita `HF_TOKEN`. | `prompt` (obligatorio). `modelo` (default `"google/gemma-3-1b-it"`), `max_new_tokens` (default 128), `temperatura` (default 0.0). |
| `gemini_api` | Pasa el texto por Gemini vía la API de Google (`google-genai`). **Manda los mensajes a Google.** Necesita `GEMINI_API_KEY`. | `modelo` y `prompt` (obligatorios). `max_output_tokens` (default 256), `temperatura` (default 0.0), `sin_razonamiento` (default `true`), `reintentos` (default 5). |

### `clean_noise` en detalle

| Parámetro | Valores | Default | Qué hace |
|---|---|---|---|
| `quitar_urls` | bool | `true` | Saca URLs (`http(s)://...`, `www...`). |
| `quitar_menciones` | bool | `true` | Saca menciones `@usuario`. |
| `quitar_puntuacion` | bool | `true` | Saca signos de puntuación (incluye los propios del español: `¿ ¡ « » " '` etc.). |
| `minusculas` | bool | `false` | Pasa todo el texto a minúsculas. |
| `fecha_hora` | `"proteger"` \| `"etiquetar"` \| `"borrar"` \| `null` | `null` (no toca) | "proteger" la deja intacta (protegida de que `quitar_puntuacion` le rompa los separadores); "etiquetar" la reemplaza por `etq_fecha`/`etq_hora`; "borrar" la saca. Reconoce `20/09/2026`, `2026-09-20`, `20 de setiembre (de 2026)` (sólo con nombre de mes: "2 de ellos" no es fecha), `14:30`, `9 pm`, `20 hs`. |
| `digitos` | `"proteger"` \| `"etiquetar"` \| `null` | `null` (no toca) | Igual que `fecha_hora` pero para números sueltos (los que no eran parte de una fecha/hora ya resuelta); "etiquetar" reemplaza por `etq_num`. No tiene "borrar". |
| `hashtags_libreria` | `"camelcase"` \| `"wordninja"` \| `null` | `null` (no segmenta) | Segmenta `#TodoEstaBien` en `Todo Esta Bien`. **Para español usar `"camelcase"`** (regex, sin librería). `"wordninja"` usa frecuencias del inglés y en español rompe las palabras (`#TodoEstaBien` -> "To doEs taBi en"). |
| `emoji_accion` | `"borrar"` \| `"etiquetar"` | `"borrar"` | "etiquetar" reemplaza el emoji por su descripción en vez de sacarlo. |
| `emoji_formato` | `"texto"` \| `"token"` | `"texto"` | Sólo con "etiquetar". "texto": palabras sueltas (`cara sonriendo`), para embeddings/LLM. "token": un único token (`emoji_cara_sonriendo`), para bolsa de palabras (LDA/BTM). |
| `emoji_libreria` | `"emoji"` \| `"demoji"` | `"emoji"` | Librería usada para detectar/convertir emojis. `"emoji"` describe en español; `"demoji"` sólo en inglés. |

Las etiquetas (`etq_fecha`, `etq_hora`, `etq_num`, `emoji_...`) no son
palabras del español a propósito: con `minusculas`, una etiqueta `FECHA`
pasaba a ser `fecha` y se mezclaba con la palabra "fecha" escrita en el
mensaje. Tampoco las modifican `quitar_puntuacion`, `minusculas` ni
`lemmatize`.

> **Nota sobre `normalize_orthography` con `autocorrect`:** para idiomas que
> no trae embebidos, esta librería descarga el diccionario la primera vez
> desde una URL externa (en la prueba local lo bajó de gateways de IPFS, y
> tres de los cuatro fallaron). Si el contenedor del orquestador no tiene
> salida a internet, instanciarla para `"es"` falla. `"spellchecker"` no
> tiene esta dependencia porque empaqueta sus diccionarios.

> **Nota sobre dependencias que descargan datos en tiempo de ejecución:**
> además de `autocorrect`, estas opciones pueden fallar sin salida a
> internet: `lemmatize` con `libreria: "stanza"` (descarga el modelo del
> idioma), `lemmatize` con `"spacy"` si el modelo no se instaló antes con
> `python -m spacy download`, `llm_process`/`gemma_local` (descargan el
> modelo de HuggingFace Hub, de cientos de MB a varios GB) y `gemini_api`
> (necesita red en cada mensaje). Conviene resolver esas descargas al
> construir la imagen del orquestador o en el setup del cluster, no dejarlas
> para la primera corrida en producción. `demoji` 2.x ya no descarga nada:
> trae su tabla empaquetada.

> **Nota sobre `llm_process` y `gemma_local`:** son mucho más lentos que el
> resto de los pasos (inferencia de un modelo de lenguaje por mensaje) y no
> son deterministas si `temperatura` > 0. En la prueba local, en CPU, un
> modelo de 135M parámetros tardó ~5 s por mensaje; uno de 1,5B–2B va a
> tardar bastante más. Antes de usarlos en un backfill grande, medir tiempo
> por mensaje y considerar GPU o correrlos sólo sobre una muestra.

> **Nota sobre `gemini_api`:** cada mensaje se manda a los servidores de
> Google, tiene costo y está sujeto a límites de pedidos por minuto/día.
> Confirmar con el equipo antes de correrlo sobre el corpus real.

## Compatibilidad con Python 3.11 y el cluster

El orquestador (`orchestrators/processing/Dockerfile`, `python:3.11-slim`) y
el ejecutor del cluster (`processing_standalone`, imagen Singularity
`python311.sif`) corren Python 3.11. Todas las librerías de
`requirements.txt` y `requirements-llm.txt` se instalaron y se probaron en un
venv con **Python 3.11.15** (septiembre de 2026), y **ninguna es
incompatible con 3.11**. `ekphrasis` se sacó del paquete por otros motivos:
sólo traía corpus en inglés y descargaba sus estadísticas de internet.

Lo que sí limita en el cluster no es la versión de Python sino la red y la
memoria (el `sbatch` de ejemplo pide `--mem=2048`; el proyecto no usa GPU).
La columna "Internet" dice si el paso necesita red al correr; lo que dice
"sólo en el setup" lo descarga `processing_standalone/run.sh --setup`:

| Paso / opción | Librería (versión probada) | Archivo | Python 3.11 | Internet | Notas para el cluster |
|---|---|---|---|---|---|
| `identity`, `delete_stopwords`, `expand_slang`, `dictionary_filter` | librería estándar | — | ✅ | No | — |
| `clean_noise` base, `hashtags_libreria: "camelcase"` | librería estándar | — | ✅ | No | — |
| `clean_noise` `emoji_libreria: "emoji"` | `emoji` 2.16.0 | `requirements.txt` | ✅ | No | — |
| `clean_noise` `emoji_libreria: "demoji"` | `demoji` 2.0.0 | `requirements.txt` | ✅ | No | — |
| `clean_noise` `hashtags_libreria: "wordninja"` | `wordninja` 2.0.0 | `requirements.txt` | ✅ | No | Malo para español (ver arriba). |
| `normalize_orthography` `"spellchecker"` | `pyspellchecker` 0.8.2 | `requirements.txt` | ✅ | No | Su diccionario no tiene conjugaciones ni plurales: "corrige" palabras correctas ("corriendo" -> "corrigendo"). No recomendado. Con `distancia: 2` (default) ~0,75 s por mensaje; con 1, ~20 ms. |
| `normalize_orthography` `"autocorrect"` | `autocorrect` 2.6.1 | `requirements.txt` | ✅ | Sólo en el setup | ~0,7 ms por mensaje. |
| `lemmatize` `"simplemma"` | `simplemma` 2.0.0 | `requirements.txt` | ✅ | No | La más liviana. |
| `lemmatize` `"spacy"` | `spacy` 3.8.16 + `es_core_news_sm` | `requirements.txt` | ✅ | Sólo en el setup | — |
| `lemmatize` `"stanza"` | `stanza` 1.14.0 (sólo se verificó la instalación) | `requirements-llm.txt` | ✅ | Sólo en el setup (`--con-llm`) | Depende de `torch`: pesa y consume memoria. |
| `llm_process`, `gemma_local` | `transformers` 5.17.0, `torch` 2.14.0 (CPU) | `requirements-llm.txt` | ✅ | Sólo en el setup (`--con-llm --modelos-hf`) | Un modelo de 1,5B en float32 ocupa ~6 GB de RAM: no entra en `--mem=2048`. |
| `gemini_api` | `google-genai` 2.25.0 | `requirements-llm.txt` | ✅ | **Sí, en cada mensaje** | Sólo si el nodo de cómputo tiene salida a internet. |

## Agregar un paso nuevo

1. Crear `steps/mi_paso.py` con la firma `(text: str, params: dict) -> str`
   decorada con `@step("mi_paso")`.
2. Sumar `from . import mi_paso` a la lista de imports al final de
   `steps/__init__.py` (si no se importa, el decorador nunca corre y el
   registro no lo ve).
3. Dar de alta la fila correspondiente en la tabla `preprocessing` (ver
   sección siguiente).

## Alta de pasos en el catálogo (SQL)

Los pasos que ya existen en código (`identity`, `clean_noise`,
`delete_stopwords`, `normalize_orthography`, `dictionary_filter`,
`lemmatize`, `expand_slang`, `llm_process`, `gemma_local`, `gemini_api`)
todavía no tienen fila en la tabla `preprocessing`. Las sentencias de abajo los dan de alta, usando como
referencia el modelo ORM:

```python
class Preprocessing(Base):
    """Catálogo de pasos de preprocesamiento, versionados de a uno."""
    __tablename__ = "preprocessing"

    id_p = Column(Integer, primary_key=True, autoincrement=True)
    name_p = Column(String(100), nullable=False)
    date_p = Column(TIMESTAMP)
    desc_p = Column(String(500))
    version_p = Column(String(20), nullable=False)
    params_p = Column(JSON(), nullable=True)
```

`id_p` es autoincremental y no se incluye. `date_p` usa `CURRENT_TIMESTAMP`
del motor. `params_p.modulo` es la clave de registro en código (columna
`Clave` de la tabla anterior); el resto de las claves de cada paso replica
exactamente los nombres que ya lee `params.get(...)` en `steps/*.py`, para
no tener que tocar código al cargar estas filas.

```sql
-- identity: paso sin transformación, plantilla del mecanismo de encadenado.
INSERT INTO preprocessing (name_p, date_p, desc_p, version_p, params_p)
VALUES (
    'Identidad',
    CURRENT_TIMESTAMP,
    'No transforma el texto. Sirve para probar el encadenado de pasos sin depender de ninguna librería de NLP.',
    '1.0.0',
    '{"modulo": "identity"}'
);

-- clean_noise: limpieza de ruido superficial (URLs, menciones, puntuación),
-- protegiendo fecha/hora y dígitos para que la puntuación no les rompa los
-- separadores, y sacando emojis con la librería 'emoji'.
INSERT INTO preprocessing (name_p, date_p, desc_p, version_p, params_p)
VALUES (
    'Limpieza de ruido superficial',
    CURRENT_TIMESTAMP,
    'Saca URLs, menciones (@usuario) y puntuación. Protege fechas/horas y dígitos (no los toca la puntuación) y saca emojis con la librería emoji.',
    '2.0.0',
    '{"modulo": "clean_noise", "quitar_urls": true, "quitar_menciones": true, "quitar_puntuacion": true, "fecha_hora": "proteger", "digitos": "proteger", "emoji_accion": "borrar", "emoji_libreria": "emoji"}'
);

-- clean_noise: variante que etiqueta en vez de proteger/borrar (útil para
-- tópicos donde interesa saber "acá había una fecha/número/emoji" sin el
-- valor concreto), y normaliza a minúsculas.
INSERT INTO preprocessing (name_p, date_p, desc_p, version_p, params_p)
VALUES (
    'Limpieza de ruido superficial (etiquetado + minúsculas)',
    CURRENT_TIMESTAMP,
    'Igual que "Limpieza de ruido superficial" pero reemplaza fechas/horas por etq_fecha/etq_hora, dígitos por etq_num, convierte emojis a texto plano y pasa todo a minúsculas.',
    '2.0.0',
    '{"modulo": "clean_noise", "quitar_urls": true, "quitar_menciones": true, "quitar_puntuacion": true, "minusculas": true, "fecha_hora": "etiquetar", "digitos": "etiquetar", "emoji_accion": "etiquetar", "emoji_libreria": "emoji"}'
);

-- delete_stopwords: variante en español, usando hardware/spanish.txt.
INSERT INTO preprocessing (name_p, date_p, desc_p, version_p, params_p)
VALUES (
    'Eliminación de stopwords (español)',
    CURRENT_TIMESTAMP,
    'Saca stopwords en español según la lista de hardware/spanish.txt.',
    '1.0.0',
    '{"modulo": "delete_stopwords", "archivo": "spanish.txt"}'
);

-- delete_stopwords: variante en inglés, usando hardware/english.txt.
INSERT INTO preprocessing (name_p, date_p, desc_p, version_p, params_p)
VALUES (
    'Eliminación de stopwords (inglés)',
    CURRENT_TIMESTAMP,
    'Saca stopwords en inglés según la lista de hardware/english.txt.',
    '1.0.0',
    '{"modulo": "delete_stopwords", "archivo": "english.txt"}'
);

-- normalize_orthography: variante con pyspellchecker (sin dependencias externas).
INSERT INTO preprocessing (name_p, date_p, desc_p, version_p, params_p)
VALUES (
    'Normalización ortográfica (spellchecker)',
    CURRENT_TIMESTAMP,
    'Corrige ortografía palabra por palabra con pyspellchecker. No requiere descargar diccionarios en tiempo de ejecución.',
    '1.0.0',
    '{"modulo": "normalize_orthography", "libreria": "spellchecker", "idioma": "es"}'
);

-- normalize_orthography: variante con autocorrect (requiere validar salida a internet).
INSERT INTO preprocessing (name_p, date_p, desc_p, version_p, params_p)
VALUES (
    'Normalización ortográfica (autocorrect)',
    CURRENT_TIMESTAMP,
    'Corrige ortografía palabra por palabra con autocorrect. Para español puede requerir descargar el diccionario desde una URL externa al instanciarse.',
    '1.0.0',
    '{"modulo": "normalize_orthography", "libreria": "autocorrect", "idioma": "es"}'
);

-- dictionary_filter: placeholder, hoy se comporta como identity.
INSERT INTO preprocessing (name_p, date_p, desc_p, version_p, params_p)
VALUES (
    'Filtro por diccionario (placeholder)',
    CURRENT_TIMESTAMP,
    'Pendiente de implementación: por ahora no transforma el texto (equivale a identity). La idea es filtrar palabras ausentes de un diccionario de referencia.',
    '0.1.0',
    '{"modulo": "dictionary_filter"}'
);

-- lemmatize: variante con spaCy (es_core_news_sm).
INSERT INTO preprocessing (name_p, date_p, desc_p, version_p, params_p)
VALUES (
    'Lematización (spaCy)',
    CURRENT_TIMESTAMP,
    'Lleva cada palabra a su forma de diccionario usando spaCy (es_core_news_sm). Requiere descargar el modelo aparte con "python -m spacy download es_core_news_sm".',
    '1.0.0',
    '{"modulo": "lemmatize", "libreria": "spacy", "idioma": "es", "modelo_spacy": "es_core_news_sm"}'
);

-- lemmatize: variante con simplemma (liviana, sin descarga de modelo).
INSERT INTO preprocessing (name_p, date_p, desc_p, version_p, params_p)
VALUES (
    'Lematización (simplemma)',
    CURRENT_TIMESTAMP,
    'Lleva cada palabra a su forma de diccionario usando simplemma. No usa contexto de oración; más liviana que spaCy/stanza.',
    '1.0.0',
    '{"modulo": "lemmatize", "libreria": "simplemma", "idioma": "es"}'
);

-- lemmatize: variante con stanza (requiere descargar el modelo del idioma
-- desde internet la primera vez que se instancia el pipeline).
INSERT INTO preprocessing (name_p, date_p, desc_p, version_p, params_p)
VALUES (
    'Lematización (stanza)',
    CURRENT_TIMESTAMP,
    'Lleva cada palabra a su forma de diccionario usando stanza. Descarga el modelo del idioma la primera vez que corre; confirmar salida a internet del contenedor antes de usarla en producción.',
    '1.0.0',
    '{"modulo": "lemmatize", "libreria": "stanza", "idioma": "es"}'
);

-- expand_slang: expande jergas/abreviaturas rioplatenses usando el
-- diccionario de hardware/jergas_es.csv.
INSERT INTO preprocessing (name_p, date_p, desc_p, version_p, params_p)
VALUES (
    'Expansión de jergas (español rioplatense)',
    CURRENT_TIMESTAMP,
    'Reemplaza jergas y abreviaturas ("xq" -> "porque", "tmb" -> "también") por su forma estándar, según hardware/jergas_es.csv.',
    '1.0.0',
    '{"modulo": "expand_slang", "archivo": "jergas_es.csv"}'
);

-- llm_process: normalización/corrección vía LLM local (Qwen2.5-1.5B-Instruct).
INSERT INTO preprocessing (name_p, date_p, desc_p, version_p, params_p)
VALUES (
    'Normalización vía LLM (Qwen2.5-1.5B-Instruct)',
    CURRENT_TIMESTAMP,
    'Corrige y normaliza el texto con un LLM chico corriendo localmente (transformers). Mucho más lento que el resto de los pasos: medir tiempo por mensaje antes de usarlo en un backfill grande.',
    '1.0.0',
    '{"modulo": "llm_process", "modelo": "Qwen/Qwen2.5-1.5B-Instruct", "prompt": "Corregí errores de tipeo y normalizá el siguiente texto de una red social, sin agregar comentarios ni explicaciones, devolvé sólo el texto: {texto}", "max_new_tokens": 128, "temperatura": 0.0}'
);
```

### Pasos y variantes que faltaban

Variantes de `clean_noise` pensadas para cada familia de modelos, Salamandra
(el segundo LLM evaluado) y los dos pasos de Gemini/Gemma. Los cuatro pasos
de LLM usan el mismo prompt a propósito, para poder comparar sus salidas.

```sql
-- clean_noise: variante para modelos de bolsa de palabras (LDA, BTM):
-- minúsculas, etiquetas en vez de fechas/horas/números, hashtags separados
-- por mayúsculas y cada emoji como un único token (emoji_cara_sonriendo).
INSERT INTO preprocessing (name_p, date_p, desc_p, version_p, params_p)
VALUES (
    'Limpieza de ruido (bolsa de palabras)',
    CURRENT_TIMESTAMP,
    'Saca URLs, menciones y puntuación, pasa a minúsculas, etiqueta fechas/horas/números (etq_fecha, etq_hora, etq_num), separa hashtags por mayúsculas (#TodoEstaBien -> todo esta bien) y deja cada emoji como un token único (emoji_cara_sonriendo). Pensada para LDA/BTM.',
    '2.0.0',
    '{"modulo": "clean_noise", "quitar_urls": true, "quitar_menciones": true, "quitar_puntuacion": true, "minusculas": true, "fecha_hora": "etiquetar", "digitos": "etiquetar", "hashtags_libreria": "camelcase", "emoji_accion": "etiquetar", "emoji_formato": "token", "emoji_libreria": "emoji"}'
);

-- clean_noise: variante para embeddings/LLM (BERTopic, LLMs): conserva
-- fechas y números, separa hashtags y deja la descripción del emoji como
-- texto; no pasa a minúsculas (los modelos de embeddings usan esa señal).
INSERT INTO preprocessing (name_p, date_p, desc_p, version_p, params_p)
VALUES (
    'Limpieza de ruido (embeddings)',
    CURRENT_TIMESTAMP,
    'Saca URLs y menciones, protege fechas/horas y números, separa hashtags por mayúsculas y reemplaza emojis por su descripción en español como texto. No pasa a minúsculas. Pensada para BERTopic y LLMs.',
    '2.0.0',
    '{"modulo": "clean_noise", "quitar_urls": true, "quitar_menciones": true, "quitar_puntuacion": true, "fecha_hora": "proteger", "digitos": "proteger", "hashtags_libreria": "camelcase", "emoji_accion": "etiquetar", "emoji_formato": "texto", "emoji_libreria": "emoji"}'
);

-- llm_process: misma normalización con Salamandra (BSC), entrenado con más
-- foco en español que Qwen.
INSERT INTO preprocessing (name_p, date_p, desc_p, version_p, params_p)
VALUES (
    'Normalización vía LLM (salamandra-2b-instruct)',
    CURRENT_TIMESTAMP,
    'Corrige y normaliza el texto con BSC-LT/salamandra-2b-instruct corriendo localmente (transformers). Mismo prompt que la variante Qwen, para poder comparar. Mucho más lento que el resto de los pasos.',
    '1.0.0',
    '{"modulo": "llm_process", "modelo": "BSC-LT/salamandra-2b-instruct", "prompt": "Corregí errores de tipeo y normalizá el siguiente texto de una red social, sin agregar comentarios ni explicaciones, devolvé sólo el texto: {texto}", "max_new_tokens": 128, "temperatura": 0.0}'
);

-- gemma_local: misma normalización con Gemma 3 1B, local. Requiere HF_TOKEN
-- de una cuenta que haya aceptado la licencia de Gemma.
INSERT INTO preprocessing (name_p, date_p, desc_p, version_p, params_p)
VALUES (
    'Normalización vía Gemma (local)',
    CURRENT_TIMESTAMP,
    'Corrige y normaliza el texto con google/gemma-3-1b-it corriendo localmente (transformers). Gemma es un modelo gated: requiere HF_TOKEN. Mucho más lento que el resto de los pasos.',
    '1.0.0',
    '{"modulo": "gemma_local", "modelo": "google/gemma-3-1b-it", "prompt": "Corregí errores de tipeo y normalizá el siguiente texto de una red social, sin agregar comentarios ni explicaciones, devolvé sólo el texto: {texto}", "max_new_tokens": 128, "temperatura": 0.0}'
);

-- gemini_api: misma normalización con Gemini vía API. Manda los mensajes a
-- Google y requiere GEMINI_API_KEY. Antes de cargar la fila, revisar que el
-- id de modelo siga vigente en la documentación de la API.
INSERT INTO preprocessing (name_p, date_p, desc_p, version_p, params_p)
VALUES (
    'Normalización vía Gemini (API)',
    CURRENT_TIMESTAMP,
    'Corrige y normaliza el texto con Gemini a través de la API de Google. Envía cada mensaje a Google, tiene costo y límites de uso; requiere GEMINI_API_KEY y salida a internet.',
    '1.0.0',
    '{"modulo": "gemini_api", "modelo": "gemini-2.5-flash-lite", "prompt": "Corregí errores de tipeo y normalizá el siguiente texto de una red social, sin agregar comentarios ni explicaciones, devolvé sólo el texto: {texto}", "max_output_tokens": 256, "temperatura": 0.0, "sin_razonamiento": true}'
);
```

> La base es MariaDB: la columna `JSON` es un alias de `LONGTEXT` con un
> `CHECK (JSON_VALID(...))`, así que el literal de texto de `params_p` se
> inserta tal cual, sin `CAST`. Si el JSON está mal formado, el `INSERT`
> falla por ese `CHECK`.

## Dependencias

Están repartidas en dos archivos: `requirements.txt` (lo liviano, que usan
casi todos los pipelines) y `requirements-llm.txt` (torch, transformers,
stanza y google-genai: varios GB, sólo para los pasos de LLM y `lemmatize`
con stanza). Instalar sólo `requirements.txt` alcanza para importar
`preprocessing` y correr todo lo demás. Ojo: `orchestrators/processing/Dockerfile`
instala sólo `requirements.txt`, así que la imagen del orquestador no trae
los pasos pesados hasta que se le sume `requirements-llm.txt`.

Cada paso importa sus librerías de forma perezosa
(adentro de la función, no al tope del archivo), así que no hace falta tener
instaladas las de todos los pasos para poder importar `preprocessing`; sólo
hacen falta las del/de los paso(s) que efectivamente se vaya a correr:

- `identity`, `delete_stopwords`, `dictionary_filter`, `expand_slang` —
  sólo librería estándar.
- `normalize_orthography` — `pyspellchecker` y/o `autocorrect`, según
  `libreria`.
- `clean_noise` — `emoji` y/o `demoji`, según `emoji_libreria` (el bloque de
  emojis corre siempre, con `"emoji"` por default; ninguna de las dos
  descarga nada en tiempo de ejecución). Con `hashtags_libreria:
  "wordninja"`, además `wordninja`; `"camelcase"` no necesita nada.
- `lemmatize` — `spacy` (+ el modelo `es_core_news_sm`/`md` descargado
  aparte), `simplemma` y/o `stanza` (descarga el modelo del idioma en tiempo
  de ejecución), según `libreria`.
- `llm_process`, `gemma_local` — `transformers` (>= 4.56), `torch` y
  `huggingface_hub` (descargan el modelo la primera vez que corren; ver
  notas más arriba). `gemma_local` además necesita la variable de entorno
  `HF_TOKEN`.
- `gemini_api` — `google-genai` y la variable de entorno `GEMINI_API_KEY`.
