# lib/preprocessing

Limpieza de texto: los pasos de un pipeline de preprocesamiento. Los embeddings
y los modelos de tópicos no viven acá sino en `lib/nlp_processor`: son parte de
la ejecución de un modelo, no del preprocesamiento.

No depende de la base de datos ni de sesiones de SQLAlchemy: los pasos son
funciones puras `(text: str, params: dict) -> str`, así se pueden testear
con una lista armada a mano, sin levantar una conexión. El puente hacia la
base (`from_db_steps`) es la única función que sabe leer filas del catálogo.

## API pública

| Función | Firma | Uso |
| --- | --- | --- |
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
- **`vocabulario.py`** — no es un paso: cuenta y clasifica los tokens de textos
  ya procesados (ver "Analizar el vocabulario que sobrevive").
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
| --- | --- | --- |
| `identity` | No transforma el texto. Sirve de plantilla y para probar el encadenado. | Ninguno. |
| `clean_noise` | Saca URLs, menciones, fechas/horas, dígitos, hashtags, emojis y puntuación; opcionalmente pasa a minúsculas. | Ver detalle abajo. |
| `delete_stopwords` | Saca stopwords según una lista en `hardware/`. | `archivo` (obligatorio): `"spanish.txt"`, `"english.txt"` o `"spanish_redes.txt"` (ver abajo). |
| `normalize_orthography` | Corrige ortografía palabra por palabra. | `libreria` (obligatorio): `"spellchecker"` o `"autocorrect"`. `idioma` (default `"es"`). `distancia` (sólo `"spellchecker"`, 1 o 2, default 2; con `"autocorrect"` se ignora): con 1 es unas 50 veces más rápido. No toca las etiquetas de `clean_noise` (tokens con `_`). |
| `dictionary_filter` | Placeholder, todavía no implementado (se comporta como `identity`). | Ninguno por ahora. |
| `lemmatize` | Lleva cada palabra a su forma de diccionario ("corriendo" -> "correr"). No toca las etiquetas de `clean_noise` (tokens con `_`). | `libreria` (obligatorio): `"simplemma"` (la única opción). `idioma` (default `"es"`). |
| `expand_slang` | "Descomprime" jergas/abreviaturas a su forma estándar ("xq" -> "porque"), con el mismo mecanismo que `delete_stopwords` pero reemplazando en vez de sacando. | `archivo` (obligatorio): nombre de un CSV `jerga,expansion` en `hardware/` (por ahora `"jergas_es.csv"`). |

> Los pasos de LLM (`llm_process`, `gemma_local`, `gemini_api`) y la
> lematización con spaCy o stanza se sacaron del preprocesamiento. El LLM
> ahora es un modelo de tópicos (`LLMTopicModel`, ver
> `lib/nlp_processor/models/README.md`). Las filas del catálogo que todavía
> usen esos pasos fallan en la prueba de arranque con "módulo no registrado"
> (o, en `lemmatize`, con un error que dice que sólo queda "simplemma").

### `clean_noise` en detalle

| Parámetro | Valores | Default | Qué hace |
| --- | --- | --- | --- |
| `quitar_urls` | bool | `true` | Saca URLs (`http(s)://...`, `www...`). Con `false` las protege: salen intactas aunque se saque la puntuación. |
| `quitar_menciones` | bool | `true` | Saca menciones `@usuario`. Con `false` las protege: conservan el `@` aunque se saque la puntuación. |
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

### `spanish_redes.txt`: stopwords propias de redes

Complementa a `spanish.txt`, no lo reemplaza: va como un paso
`delete_stopwords` más, después del de `spanish.txt`. Es un archivo aparte
para no cambiar lo que ya hace el pipeline de bolsa de palabras: con la misma
lista editada, los mensajes ya procesados quedarían con la vieja y los nuevos
con la nueva, y no habría con qué comparar.

Sale de las evaluaciones de los runs de BTM 31 a 34, donde estas palabras
aparecían en el top de casi todos los tópicos sin decir nada de ninguno
(`etq_num` en 46 de 50):

- `etq_num`: la etiqueta de `clean_noise` para los números. Se etiqueta igual
  (en vez de borrar los números en `clean_noise`) para que el pipeline de
  bolsa de palabras siga siendo el mismo hasta este paso.
- `mas` y `querer`: "mas" no estaba porque `spanish.txt` sólo tiene "más", y
  "querer" porque `lemmatize` lleva "quiero", "quieren", etc. a esa forma.
- La versión sin tilde de las palabras de `spanish.txt` que la tienen
  ("tambien", "ahi", "despues", "segun"…): en redes casi no se escriben las
  tildes. Se generan automáticamente, salvo "seria" y "expreso", que sin tilde
  son otra palabra con significado ("una persona seria", "un expreso"), y
  "aestarian", que sale de una errata de `spanish.txt` ("áestarían").

Para regenerarla (desde `hardware/`):

```python
import unicodedata

def sin_tilde(w):
    sin = "".join(c for c in unicodedata.normalize("NFD", w)
                  if unicodedata.category(c) != "Mn" or c == "̃")  # conserva la ñ
    return unicodedata.normalize("NFC", sin)

base = {l.strip() for l in open("spanish.txt", encoding="utf-8") if l.strip()}
variantes = {sin_tilde(w) for w in base if " " not in w} - base
palabras = sorted((variantes | {"etq_num", "mas", "querer"}) - {"seria", "expreso", "aestarian"})
open("spanish_redes.txt", "w", encoding="utf-8").write("\n".join(palabras) + "\n")
```

> **Nota sobre `normalize_orthography` con `autocorrect`:** para idiomas que
> no trae embebidos, esta librería descarga el diccionario la primera vez
> desde una URL externa (en la prueba local lo bajó de gateways de IPFS, y
> tres de los cuatro fallaron). Si el contenedor del orquestador no tiene
> salida a internet, instanciarla para `"es"` falla. `"spellchecker"` no
> tiene esta dependencia porque empaqueta sus diccionarios.

> **Nota sobre dependencias que descargan datos en tiempo de ejecución:**
> `autocorrect` es el único caso que queda: conviene resolver esa descarga al
> construir la imagen del orquestador o en el setup del cluster, no dejarla
> para la primera corrida en producción. `demoji` 2.x ya no descarga nada:
> trae su tabla empaquetada.

## Compatibilidad con Python 3.11 y el cluster

El orquestador (`orchestrators/processing/Dockerfile`, `python:3.11-slim`) y
el ejecutor del cluster (`processing_standalone`, imagen Singularity
`python311.sif`) corren Python 3.11. Todas las librerías de
`requirements.txt` se instalaron y se probaron en un
venv con **Python 3.11.15** (septiembre de 2026), y **ninguna es
incompatible con 3.11**. `ekphrasis` se sacó del paquete por otros motivos:
sólo traía corpus en inglés y descargaba sus estadísticas de internet.

Lo que sí limita en el cluster no es la versión de Python sino la red (el
`sbatch` de ejemplo pide `--mem=2048`; el proyecto no usa GPU).
La columna "Internet" dice si el paso necesita red al correr; lo que dice
"sólo en el setup" lo descarga `processing_standalone/run.sh --setup`:

| Paso / opción | Librería (versión probada) | Archivo | Python 3.11 | Internet | Notas para el cluster |
| --- | --- | --- | --- | --- | --- |
| `identity`, `delete_stopwords`, `expand_slang`, `dictionary_filter` | librería estándar | — | ✅ | No | — |
| `clean_noise` base, `hashtags_libreria: "camelcase"` | librería estándar | — | ✅ | No | — |
| `clean_noise` `emoji_libreria: "emoji"` | `emoji` 2.16.0 | `requirements.txt` | ✅ | No | — |
| `clean_noise` `emoji_libreria: "demoji"` | `demoji` 2.0.0 | `requirements.txt` | ✅ | No | — |
| `clean_noise` `hashtags_libreria: "wordninja"` | `wordninja` 2.0.0 | `requirements.txt` | ✅ | No | Malo para español (ver arriba). |
| `normalize_orthography` `"spellchecker"` | `pyspellchecker` 0.8.2 | `requirements.txt` | ✅ | No | Su diccionario no tiene conjugaciones ni plurales: "corrige" palabras correctas ("corriendo" -> "corrigendo"). No recomendado. Con `distancia: 2` (default) ~0,75 s por mensaje; con 1, ~20 ms. |
| `normalize_orthography` `"autocorrect"` | `autocorrect` 2.6.1 | `requirements.txt` | ✅ | Sólo en el setup | ~0,7 ms por mensaje. |
| `lemmatize` `"simplemma"` | `simplemma` 2.0.0 | `requirements.txt` | ✅ | No | — |

## Pipelines validados en ClusterUY

Tres pipelines, uno por **tipo de entrada** que necesitan los modelos de
tópicos, en vez de uno por modelo: los modelos que leen lo mismo comparten
pipeline. Los tres corrieron en ClusterUY con `processing_standalone` el
2026-09-27 (runs 31, 32 y 33, sobre el mismo corpus de 5981 mensajes) y sus
resultados ya están importados en la base.

| Pipeline | `id_pp` | Modelos | Pasos |
| --- | --- | --- | --- |
| 1. Bolsa de palabras | 22 | LDA, BTM, GSDMM, ETM | `clean_noise` → `expand_slang` → `lemmatize` → `delete_stopwords` (es) → `delete_stopwords` (en) |
| 2. Embeddings | 21 | BERTopic | `clean_noise` → `expand_slang` |
| 3. LLM | 23 | `LLMTopicModel` (`lib/nlp_processor`) | `identity` |

Los `id_pp` son los de la base actual del proyecto; en otra base pueden ser
otros.

**Para correrlos en ClusterUY** (ver `orchestrators/processing_standalone/README.md`):

- Cada bloque YAML de abajo sirve tal cual como `--config` de `run.sh` (la
  sección `run:` que agrega el export de la API es opcional: son metadatos).
- **Los archivos de `hardware/` no viajan con `git pull`** (`.gitignore`
  excluye esa carpeta): hay que subir a mano `jergas_es.csv`, `spanish.txt`,
  `english.txt` y `spanish_redes.txt` (si se usa) al clon del cluster, por el
  puerto 10022. Sin ellos, los
  pipelines 1 y 2 cortan en la prueba de arranque (código 4) con
  `FileNotFoundError`.
- Ninguno necesita internet, GPU ni las dependencias de LLM: alcanza con el
  setup básico (`run.sh --setup`), 1 CPU y `--mem=2048`.
- Como referencia de velocidad, el pipeline 3 procesó los 5981 mensajes en
  0,7 s (~8900 mensajes/s).

### 1. Bolsa de palabras: LDA, BTM, GSDMM, ETM

Para modelos que cuentan palabras: lo que importa es que la misma idea se
escriba siempre igual, aunque se pierda la oración.

- `clean_noise` con la variante "bolsa de palabras": saca URLs, menciones y
  puntuación, pasa a minúsculas, cambia fechas, horas y números por
  etiquetas (`etq_fecha`, `etq_hora`, `etq_num`), separa hashtags por
  mayúsculas y deja cada emoji como un único token (`emoji_cara_sonriendo`).
- `expand_slang` va **antes** de sacar stopwords, para que `xq` pase a
  `porque` y después se elimine como cualquier otra stopword.
- `lemmatize` va **antes** de `delete_stopwords`, para que también se
  eliminen las formas lematizadas (`fue` → `ser`).
- Stopwords en español y en inglés: el corpus tiene fragmentos en inglés.

```yaml
pipeline:
  name: '1. Bolsa de palabras: LDA, BTM, GSDMM, ETM'
  steps:
  - modulo: clean_noise
    quitar_urls: true
    quitar_menciones: true
    quitar_puntuacion: true
    minusculas: true
    fecha_hora: etiquetar
    digitos: etiquetar
    hashtags_libreria: camelcase
    emoji_accion: etiquetar
    emoji_formato: token
    emoji_libreria: emoji
  - modulo: expand_slang
    archivo: jergas_es.csv
  - modulo: lemmatize
    libreria: simplemma
    idioma: es
  - modulo: delete_stopwords
    archivo: spanish.txt
  - modulo: delete_stopwords
    archivo: english.txt
  - modulo: delete_stopwords
    archivo: spanish_redes.txt
```

Ejemplo:

| Entrada | Salida |
| --- | --- |
| `El 20/09/2026 a las 14:30 juega Peñarol, vamos todos! #VamosManya https://x.com/a` | `etq_fecha etq_hora jugar peñarol manya` |
| `@steppenwolf los chiquilines estaban corriendo por las canchas tmb` | `chiquilín correr cancha` |

> Limitaciones conocidas de `simplemma`: algunos nombres propios vuelven con
> mayúscula aunque el texto ya se haya pasado a minúsculas (`uruguay` →
> `Uruguay`, que queda como una palabra distinta de `uruguay`), y hay
> lematizaciones erróneas (`frío` → `freír`).

### 2. Embeddings: BERTopic

Para modelos que leen oraciones con un modelo de embeddings: se saca el
ruido, pero se deja el texto lo más natural posible.

- `clean_noise` con la variante "embeddings": saca URLs, menciones y
  puntuación, **no** pasa a minúsculas (los modelos de embeddings usan esa
  señal), deja fechas y números como están y cambia cada emoji por su
  descripción en español como texto (`cara llorando de risa`).
- `expand_slang` para que el modelo de embeddings reciba palabras que
  conoce (`xq` → `porque`).
- **Sin** stopwords ni lematización: el modelo de embeddings necesita la
  oración completa, y BERTopic saca las stopwords después, en su propio
  vectorizador, sólo para armar la descripción de cada tópico.

```yaml
pipeline:
  name: '2. Embeddings: BERTopic'
  steps:
  - modulo: clean_noise
    quitar_urls: true
    quitar_menciones: true
    quitar_puntuacion: true
    fecha_hora: proteger
    digitos: proteger
    hashtags_libreria: camelcase
    emoji_accion: etiquetar
    emoji_formato: texto
    emoji_libreria: emoji
  - modulo: expand_slang
    archivo: jergas_es.csv
  - modulo: delete_stopwords
    archivo: spanish_redes.txt
```

Ejemplo:

| Entrada | Salida |
| --- | --- |
| `El 20/09/2026 a las 14:30 juega Peñarol, vamos todos! #VamosManya https://x.com/a` | `El 20/09/2026 a las 14:30 juega Peñarol vamos todos Vamos Manya` |
| `@steppenwolf los chiquilines estaban corriendo por las canchas tmb` | `los chiquilines estaban corriendo por las canchas también` |

> `jergas_es.csv` deja afuera a propósito las abreviaturas ambiguas (`pa`,
> que también es la exclamación uruguaya, o `x`, que también es la red
> social): el criterio está en el docstring de `steps/expand_slang.py`.

### 3. LLM

Para `LLMTopicModel` (ver `lib/nlp_processor/models/README.md`): el LLM
entiende mejor el mensaje original que cualquier versión limpiada, así que
no se transforma nada. Existe como pipeline para que el run tenga un `id_pp`
y los textos queden en `message_versions` como los de los otros modelos.

```yaml
pipeline:
  name: 3. LLM
  steps:
  - modulo: identity
```

## Analizar el vocabulario que sobrevive

Para ver qué palabras no está filtrando un pipeline, y decidir qué sumar a las
listas de `hardware/` o a los pasos:

```bash
docker exec processing_orchestrator python analizar_vocabulario.py --id-pp 11 --cada 300
```

Recorre lo que el pipeline ya dejó en `message_versions` (sólo lee), imprime un
resumen por categoría y escribe `exports/vocabulario_pp<id>.csv` (en
`orchestrators/processing/exports/`, fuera de git) con una fila por token:
ocurrencias, en cuántos mensajes aparece y un mensaje de ejemplo.

- `--cada N` analiza 1 de cada N mensajes; sin la opción, todos.
- `--min-ocurrencias` (default 2) deja fuera del CSV los tokens que aparecen
  menos veces; el resumen los cuenta igual.
- `--umbral-frecuente` (default 1): % de mensajes desde el que un token sin
  otra señal de ruido se marca como candidato a stopword.

Las categorías (`lib/preprocessing/vocabulario.py`, funciones puras) son
heurísticas para ordenar la revisión, no un veredicto. `en_lista` es la única
que indica un error: un token que está en las listas del propio pipeline y
sobrevivió igual. `sin_tilde` es menos confiable en un pipeline sin
lematización, donde "paso" y "pasó" son dos palabras válidas.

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
`lemmatize`, `expand_slang`)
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

-- delete_stopwords: stopwords propias de redes, usando
-- hardware/spanish_redes.txt. Va después de la de español.
INSERT INTO preprocessing (name_p, date_p, desc_p, version_p, params_p)
VALUES (
    'Eliminación de stopwords (redes)',
    CURRENT_TIMESTAMP,
    'Saca etq_num, mas, querer y la versión sin tilde de las stopwords en español, según hardware/spanish_redes.txt.',
    '1.0.0',
    '{"modulo": "delete_stopwords", "archivo": "spanish_redes.txt"}'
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

-- lemmatize: variante con simplemma (liviana, sin descarga de modelo).
INSERT INTO preprocessing (name_p, date_p, desc_p, version_p, params_p)
VALUES (
    'Lematización (simplemma)',
    CURRENT_TIMESTAMP,
    'Lleva cada palabra a su forma de diccionario usando simplemma. No usa contexto de oración.',
    '1.0.0',
    '{"modulo": "lemmatize", "libreria": "simplemma", "idioma": "es"}'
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

```

### Pasos y variantes que faltaban

Variantes de `clean_noise` pensadas para cada familia de modelos.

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

```

> La base es MariaDB: la columna `JSON` es un alias de `LONGTEXT` con un
> `CHECK (JSON_VALID(...))`, así que el literal de texto de `params_p` se
> inserta tal cual, sin `CAST`. Si el JSON está mal formado, el `INSERT`
> falla por ese `CHECK`.

## Dependencias

Todo está en `requirements.txt`: son librerías livianas y ninguna necesita
GPU. Las dependencias pesadas (torch, transformers, google-genai) ya no son
de este paquete: las usa el modelo de tópicos LLM y están en
`lib/nlp_processor/requirements-llm.txt`.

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
- `lemmatize` — `simplemma`.
