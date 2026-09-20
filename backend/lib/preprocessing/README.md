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
| `normalize_orthography` | Corrige ortografía palabra por palabra. | `libreria` (obligatorio): `"spellchecker"` o `"autocorrect"`. `idioma` (default `"es"`). |
| `dictionary_filter` | Placeholder, todavía no implementado (se comporta como `identity`). | Ninguno por ahora. |
| `lemmatize` | Lleva cada palabra a su forma de diccionario ("corriendo" -> "correr"). | `libreria` (obligatorio): `"spacy"`, `"simplemma"` o `"stanza"`. `idioma` (default `"es"`). `modelo_spacy` (sólo con `"spacy"`, default `"es_core_news_sm"`). |
| `expand_slang` | "Descomprime" jergas/abreviaturas a su forma estándar ("xq" -> "porque"), con el mismo mecanismo que `delete_stopwords` pero reemplazando en vez de sacando. | `archivo` (obligatorio): nombre de un CSV `jerga,expansion` en `hardware/` (por ahora `"jergas_es.csv"`). |
| `llm_process` | Pasa el texto por un LLM instruction-tuned local (`transformers`) según una instrucción libre. | `modelo` (obligatorio): id de HuggingFace Hub. `prompt` (obligatorio): template con `{texto}`. `max_new_tokens` (default 128), `temperatura` (default 0.0). |

### `clean_noise` en detalle

| Parámetro | Valores | Default | Qué hace |
|---|---|---|---|
| `quitar_urls` | bool | `true` | Saca URLs (`http(s)://...`, `www...`). |
| `quitar_menciones` | bool | `true` | Saca menciones `@usuario`. |
| `quitar_puntuacion` | bool | `true` | Saca signos de puntuación (incluye los propios del español: `¿ ¡ « » " '` etc.). |
| `minusculas` | bool | `false` | Pasa todo el texto a minúsculas. |
| `fecha_hora` | `"proteger"` \| `"etiquetar"` \| `"borrar"` \| `null` | `null` (no toca) | "proteger" la deja intacta (protegida de que `quitar_puntuacion` le rompa los separadores); "etiquetar" la reemplaza por `FECHA`/`HORA`; "borrar" la saca. |
| `digitos` | `"proteger"` \| `"etiquetar"` \| `null` | `null` (no toca) | Igual que `fecha_hora` pero para números sueltos (los que no eran parte de una fecha/hora ya resuelta); "etiquetar" reemplaza por `NUM`. No tiene "borrar". |
| `hashtags_libreria` | `"ekphrasis"` \| `"wordninja"` \| `null` | `null` (no segmenta) | Segmenta `#TodoEstaBien` en `Todo Esta Bien`. Ambas librerías traen corpus en inglés por default; para español el resultado puede ser flojo (ver docstring de `clean_noise.py`). |
| `emoji_accion` | `"borrar"` \| `"etiquetar"` | `"borrar"` | "etiquetar" convierte el emoji a texto plano (p. ej. "cara sonriendo") en vez de sacarlo. |
| `emoji_libreria` | `"emoji"` \| `"demoji"` | `"emoji"` | Librería usada para detectar/convertir emojis. |

> **Nota sobre `normalize_orthography` con `autocorrect`:** para idiomas que
> no trae embebidos, esta librería descarga el diccionario la primera vez
> desde una URL externa. Si el contenedor del orquestador no tiene salida a
> internet, instanciarla para `"es"` falla. Confirmar esto en el entorno real
> antes de usar `"autocorrect"` en producción; `"spellchecker"` no tiene esta
> dependencia porque empaqueta sus diccionarios.

> **Nota sobre dependencias que descargan datos en tiempo de ejecución:**
> además de `autocorrect`, tres opciones nuevas hacen lo mismo y pueden
> fallar sin salida a internet: `clean_noise` con `emoji_libreria: "demoji"`
> (descarga la tabla de códigos), `lemmatize` con `libreria: "stanza"`
> (descarga el modelo del idioma) y `llm_process` (descarga el modelo de
> HuggingFace Hub, varios GB). Conviene resolver esa descarga en tiempo de
> build de la imagen del orquestador, no dejarla para la primera corrida en
> producción.

> **Nota sobre `hashtags_libreria`:** ni `ekphrasis` ni `wordninja` traen
> corpus de segmentación en español por default (sólo inglés/twitter); para
> texto en español la segmentación puede salir pobre hasta que se entrene o
> cargue un corpus propio para alguna de las dos.

> **Nota sobre `llm_process`:** es mucho más lento que el resto de los pasos
> (inferencia de un modelo de lenguaje por mensaje) y no es determinista si
> `temperatura` > 0. Antes de dejarlo en un pipeline productivo sobre un
> backfill grande, medir tiempo por mensaje; puede convenir correrlo sólo
> sobre una muestra.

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
`lemmatize`, `expand_slang`, `llm_process`) todavía no tienen fila en la
tabla `preprocessing`. Las sentencias de abajo los dan de alta, usando como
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
    'Igual que "Limpieza de ruido superficial" pero reemplaza fechas/horas por FECHA/HORA, dígitos por NUM, convierte emojis a texto plano y pasa todo a minúsculas.',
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

> Ajustar la sintaxis del literal JSON de `params_p` según el motor de base
> de datos (Postgres acepta el cast implícito de un string a `json`/`jsonb`;
> otros motores pueden requerir `CAST(... AS JSON)` o un tipo `JSON_OBJECT`).

## Dependencias

Ver `requirements.txt`. Cada paso importa sus librerías de forma perezosa
(adentro de la función, no al tope del archivo), así que no hace falta tener
instaladas las de todos los pasos para poder importar `preprocessing`; sólo
hacen falta las del/de los paso(s) que efectivamente se vaya a correr:

- `identity`, `clean_noise` (sin `emoji_libreria`/`hashtags_libreria`),
  `delete_stopwords`, `dictionary_filter`, `expand_slang` — sólo librería
  estándar.
- `normalize_orthography` — `pyspellchecker` y/o `autocorrect`, según
  `libreria`.
- `clean_noise` con `emoji_libreria` — `emoji` y/o `demoji`, según cuál se
  use (`emoji` no requiere descarga en tiempo de ejecución, `demoji` sí).
- `clean_noise` con `hashtags_libreria` — `wordninja` y/o `ekphrasis`, según
  cuál se use.
- `lemmatize` — `spacy` (+ el modelo `es_core_news_sm`/`md` descargado
  aparte), `simplemma` y/o `stanza` (descarga el modelo del idioma en tiempo
  de ejecución), según `libreria`.
- `llm_process` — `transformers`, `torch` y `huggingface_hub` (descarga el
  modelo la primera vez que corre; ver nota en la sección anterior).
