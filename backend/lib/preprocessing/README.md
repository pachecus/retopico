# lib/preprocessing

[← Volver al índice](../../../README.md#mapa-de-la-documentación)

Limpieza de texto: los pasos de un pipeline de preprocesamiento. Los embeddings
y los modelos de tópicos no viven acá sino en [`lib/nlp_processor`](../nlp_processor/README.md): son parte de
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
| `from_file_steps` | `from_file_steps(config: dict) -> list[tuple[str, dict]]` | Lo mismo que `from_db_steps`, pero desde un archivo de configuración ya parseado (YAML). Valida cada `modulo` antes de devolver nada. Lo usa el ejecutor del cluster, que no tiene catálogo. |
| `available` | `available() -> list[str]` | Claves de pasos registrados en código. Útil para un log o un chequeo de arranque. |
| `get` | `get(key: str) -> Step` | Función registrada para una clave puntual. |

```python
from lib.preprocessing import apply, from_db_steps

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
| --- | --- | --- |
| `identity` | No transforma el texto. Sirve de plantilla y para probar el encadenado. | Ninguno. |
| `clean_noise` | Saca URLs, menciones, fechas/horas, dígitos, hashtags, emojis, puntuación y símbolos; opcionalmente pasa a minúsculas. | Ver detalle abajo. |
| `normalize_repetitions` | Colapsa las letras estiradas ("noooo" -> "no") y, opcionalmente, unifica o saca las risas ("jajajaja", "xd"). No toca las etiquetas de `clean_noise` (tokens con `_`), los números ni los números romanos. | `risas`: `"unificar"` (todas pasan a `jaja`) \| `"borrar"` \| `null` (default, no las toca). |
| `delete_stopwords` | Saca stopwords según una lista en `hardware/`. | `archivo` (obligatorio): `"spanish.txt"`, `"english.txt"`, `"spanish_redes.txt"` o `"spanish_muletillas.txt"` (ver abajo). |
| `normalize_orthography` | Corrige ortografía palabra por palabra. | `libreria` (obligatorio): `"spellchecker"` o `"autocorrect"`. `idioma` (default `"es"`). `distancia` (sólo `"spellchecker"`, 1 o 2, default 2; con `"autocorrect"` se ignora): con 1 es unas 50 veces más rápido. No toca las etiquetas de `clean_noise` (tokens con `_`). |
| `dictionary_filter` | Placeholder, todavía no implementado (se comporta como `identity`). | Ninguno por ahora. |
| `lemmatize` | Lleva cada palabra a su forma de diccionario ("corriendo" -> "correr"). No toca las etiquetas de `clean_noise` (tokens con `_`). | `libreria` (obligatorio): `"simplemma"` (la única opción). `idioma` (default `"es"`). |
| `expand_slang` | "Descomprime" jergas/abreviaturas a su forma estándar ("xq" -> "porque"), con el mismo mecanismo que `delete_stopwords` pero reemplazando en vez de sacando. | `archivo` (obligatorio): nombre de un CSV `jerga,expansion` en `hardware/`: `"jergas_es.csv"`, `"tildes_es.csv"` o `"jergas_lemas_es.csv"` (ver abajo). |

> Los pasos de LLM (`llm_process`, `gemma_local`, `gemini_api`) y la
> lematización con spaCy o stanza se sacaron del preprocesamiento. Las filas
> del catálogo que todavía usen esos pasos fallan en la prueba de arranque con "módulo no registrado"
> (o, en `lemmatize`, con un error que dice que sólo queda "simplemma").

### `clean_noise` en detalle

| Parámetro | Valores | Default | Qué hace |
| --- | --- | --- | --- |
| `quitar_urls` | bool | `true` | Saca URLs (`http(s)://...`, `www...`). Con `false` las protege: salen intactas aunque se saque la puntuación. |
| `quitar_menciones` | bool | `true` | Saca menciones `@usuario`. Con `false` las protege: conservan el `@` aunque se saque la puntuación. |
| `quitar_puntuacion` | bool | `true` | Saca signos de puntuación (incluye los propios del español: `¿ ¡ « » " '` etc.). |
| `minusculas` | bool | `false` | Pasa todo el texto a minúsculas. |
| `fecha_hora` | `"proteger"` \| `"etiquetar"` \| `"borrar"` \| `null` | `null` (no toca) | "proteger" la deja intacta (protegida de que `quitar_puntuacion` le rompa los separadores); "etiquetar" la reemplaza por `etq_fecha`/`etq_hora`; "borrar" la saca. Reconoce `20/09/2026`, `2026-09-20`, `20 de setiembre (de 2026)` (sólo con nombre de mes: "2 de ellos" no es fecha), `14:30`, `9 pm`, `20 hs`. |
| `digitos` | `"proteger"` \| `"etiquetar"` \| `"borrar"` \| `null` | `null` (no toca) | Igual que `fecha_hora` pero para números sueltos (los que no eran parte de una fecha/hora ya resuelta); "etiquetar" reemplaza por `etq_num` y "borrar" los saca (`covid19` -> `covid`). |
| `quitar_simbolos` | bool | `false` | Saca todo lo que no sea letra, número ni espacio, por categoría de Unicode y no por lista: símbolos (`°`, `•`, `´`, `€`, `❯`) y caracteres invisibles (espacio de ancho cero, guion blando). Incluye toda la puntuación. Además decodifica las entidades HTML (`&amp;`, `&#x200B;`), que si no quedaban como palabras (`amp`, `x200B`). Apagada por default para que los pipelines ya corridos sigan dando lo mismo. |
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

Sale de las evaluaciones de cuatro runs de BTM, donde estas palabras aparecían
en el top de casi todos los tópicos sin decir nada de ninguno (`etq_num` en 46
de 50; medido en octubre de 2026):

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

### Listas para el ruido de redes

Tres archivos más de `hardware/`, que usan los pipelines recomendados (ver
más abajo). Son archivos nuevos y no ediciones de `jergas_es.csv` o
`spanish_redes.txt`, por el mismo motivo que `spanish_redes.txt` es un archivo
aparte: lo ya procesado con las listas viejas tiene que poder reproducirse.

Salen del vocabulario que dejaron los pipelines anteriores (cada token con su
cantidad de ocurrencias), medido el 2026-10-10 sobre 3,3 millones de mensajes
del de bolsa de palabras y 1,1 millones del de embeddings.

- **`spanish_muletillas.txt`** (stopwords, 38 palabras): saludos y cortesía
  (`hola`, `gracias`, `saludos`, `favor`), voseo (`vos`, `sos`, `vas`,
  `tenés`, `podés`, `querés`, con y sin tilde), muletillas (`tipo`, `claro`,
  `capaz`, `che`, `dale`, `obvio`, `osea`) e interjecciones (`ay`, `uh`,
  `uf`, `ta`). Aparecían en más del 1% de los mensajes sin decir nada del
  tema. Va como un paso `delete_stopwords` más, después de
  `spanish_redes.txt`. No tiene palabras de contenido aunque sean frecuentes
  (`gobierno`, `país`), ni un filtro por largo: `fa` (Frente Amplio), `pc` o
  `dt` son tokens cortos con significado.
- **`tildes_es.csv`** (para `expand_slang`, 7.858 pares `pais,país`): repone
  la tilde. En el pipeline de bolsa de palabras, `pais` y `país` eran dos
  palabras distintas, y como ésas había 618.891 ocurrencias. Un par entra si
  la forma con tilde es más frecuente que la sin tilde; si la forma sin tilde
  existe como palabra para `simplemma` (`toco`, `papa`, `ira`), tiene que ser
  al menos el doble, porque con menos evidencia puede ser la otra palabra.
  Excepciones revisadas a mano: entra `futbol`; quedan afuera `termino`,
  `mama`, `brasil` y `pregunto`. Va **antes** de `lemmatize` y de las
  stopwords, para que esos pasos reciban la palabra bien escrita. No es un
  corrector: `normalize_orthography` se probó para esto y rompe nombres
  propios y jerga (`orsi` -> `ori`, `cosse` -> `coste`, `laburar` ->
  `labrar`).
- **`jergas_lemas_es.csv`** (para `expand_slang`, 160 filas): las jergas de
  `jergas_es.csv` con la expansión ya lematizada, más tres lemas que
  `simplemma` da mal (`salar` -> `salir`, por "sale"; `queda` -> `quedar`;
  `gana` -> `ganar`). Va **después** de `lemmatize`: una forma que no está en
  `jergas_es.csv` ("morfamos", "teles") pasa de largo por `expand_slang`, y
  `lemmatize` la lleva justo a una que sí está ("morfar", "tele"). Es un
  archivo aparte y no una segunda pasada de `jergas_es.csv` porque la misma
  fila del catálogo no puede estar dos veces en un pipeline (la clave de
  `pipeline_sequence` es `id_p` + `id_pp`), y porque a esa altura la
  expansión ya no pasa por `lemmatize`.

> **Nota sobre `normalize_orthography` con `autocorrect`:** para idiomas que
> no trae embebidos, esta librería descarga el diccionario la primera vez
> desde una URL externa (en la prueba local de septiembre de 2026 lo bajó de
> gateways de IPFS, y tres de los cuatro fallaron). Si el contenedor del orquestador no tiene
> salida a internet, instanciarla para `"es"` falla. `"spellchecker"` no
> tiene esta dependencia porque empaqueta sus diccionarios.

> **Nota sobre dependencias que descargan datos en tiempo de ejecución:**
> `autocorrect` es el único caso que queda: conviene resolver esa descarga al
> construir la imagen del orquestador o en el setup del cluster, no dejarla
> para la primera corrida en producción. `demoji` 2.x ya no descarga nada:
> trae su tabla empaquetada.

## Compatibilidad con Python 3.11 y el cluster

El orquestador (`orchestrators/processing/Dockerfile`, `python:3.11-slim`) y
el ejecutor del cluster ([`cluster_preprocessing`](../../orchestrators/cluster/cluster_preprocessing/README.md), imagen Singularity
`python311.sif`) corren Python 3.11. Todas las librerías de
`requirements.txt` se instalaron y se probaron en un
venv con **Python 3.11.15** (septiembre de 2026), y **ninguna es
incompatible con 3.11**. `ekphrasis` se sacó del paquete por otros motivos:
sólo traía corpus en inglés y descargaba sus estadísticas de internet.

Lo que sí limita en el cluster no es la versión de Python sino la red (el
`sbatch` de ejemplo pide `--mem=2048`; el proyecto no usa GPU).
La columna "Internet" dice si el paso necesita red al correr; lo que dice
"sólo en el setup" lo descarga `cluster_preprocessing/run.sh --setup`:

| Paso / opción | Librería (versión probada) | Archivo | Python 3.11 | Internet | Notas para el cluster |
| --- | --- | --- | --- | --- | --- |
| `identity`, `delete_stopwords`, `expand_slang`, `dictionary_filter`, `normalize_repetitions` | librería estándar | — | ✅ | No | — |
| `clean_noise` base, `hashtags_libreria: "camelcase"` | librería estándar | — | ✅ | No | — |
| `clean_noise` `emoji_libreria: "emoji"` | `emoji` 2.16.0 | `requirements.txt` | ✅ | No | — |
| `clean_noise` `emoji_libreria: "demoji"` | `demoji` 2.0.0 | `requirements.txt` | ✅ | No | — |
| `clean_noise` `hashtags_libreria: "wordninja"` | `wordninja` 2.0.0 | `requirements.txt` | ✅ | No | Malo para español (ver arriba). |
| `normalize_orthography` `"spellchecker"` | `pyspellchecker` 0.8.2 | `requirements.txt` | ✅ | No | Su diccionario no tiene conjugaciones ni plurales: "corrige" palabras correctas ("corriendo" -> "corrigendo"). No recomendado. Con `distancia: 2` (default) ~0,75 s por mensaje; con 1, ~20 ms (medido en septiembre de 2026). |
| `normalize_orthography` `"autocorrect"` | `autocorrect` 2.6.1 | `requirements.txt` | ✅ | Sólo en el setup | ~0,7 ms por mensaje (medido en septiembre de 2026). |
| `lemmatize` `"simplemma"` | `simplemma` 2.0.0 | `requirements.txt` | ✅ | No | — |

## Pipelines recomendados

Tres pipelines, uno por **tipo de entrada** que necesitan los modelos de
tópicos, en vez de uno por modelo: los modelos que leen lo mismo comparten
pipeline.

| Pipeline | Modelos | Pasos |
| --- | --- | --- |
| 1. Bolsa de palabras | LDA, BTM, GSDMM, ETM | `clean_noise` → `normalize_repetitions` → `expand_slang` (tildes) → `expand_slang` (jergas) → `lemmatize` → `clean_noise` (minúsculas) → `expand_slang` (jergas lematizadas) → `delete_stopwords` (es, en, redes, muletillas) |
| 2. Embeddings | BERTopic | `clean_noise` → `normalize_repetitions` → `expand_slang` (tildes) → `expand_slang` (jergas) → `delete_stopwords` (es, en, redes, muletillas) |
| 3. LLM | Modelos LLM | `identity` |

Los pipelines 1 y 2 son la **segunda versión**. La primera corrió en
ClusterUY con `cluster_preprocessing` el 2026-09-27 (sobre el mismo corpus de
5981 mensajes) y es la que procesó lo que ya está en `message_versions`. La
segunda se probó sobre una muestra de 10.863 mensajes, medida en octubre de
2026 (ver "Qué cambió respecto de la primera versión"). El SQL para darla de
alta está en "Pasos de los pipelines recomendados".

**Para correrlos en ClusterUY** (ver `orchestrators/cluster/cluster_preprocessing/README.md`):

- Cada bloque YAML de abajo sirve tal cual como `--config` de `run.sh` (la
  sección `run:` que agrega el export de la API es opcional: son metadatos).
- **Los archivos de `hardware/` no viajan con `git pull`** (`.gitignore`
  excluye esa carpeta): hay que subir a mano `jergas_es.csv`,
  `tildes_es.csv`, `jergas_lemas_es.csv`, `spanish.txt`, `english.txt`,
  `spanish_redes.txt` y `spanish_muletillas.txt` al clon del cluster, por el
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

- `clean_noise` con la variante "bolsa de palabras": saca URLs, menciones,
  puntuación, símbolos e invisibles (`quitar_simbolos`), fechas, horas,
  números y emojis; pasa a minúsculas y separa los hashtags por mayúsculas.
  Ya no deja etiquetas (`etq_fecha`, `etq_hora`, `emoji_...`): en la primera
  versión, `emoji_corazón_rojo` era el token más frecuente de todo el corpus.
- `normalize_repetitions` con `risas: borrar`, **antes** de las listas: así
  `noooo` llega como `no` a las stopwords y `holaaa` como `hola`.
- `expand_slang` con `tildes_es.csv` y después con `jergas_es.csv`, **antes**
  de lematizar y de sacar stopwords: `pais` pasa a `país`, y `xq` a `porque`,
  que después se elimina como cualquier otra stopword.
- `lemmatize` va **antes** de `delete_stopwords`, para que también se
  eliminen las formas lematizadas (`fue` → `ser`).
- Un segundo `clean_noise` que sólo pasa a minúsculas: `simplemma` devuelve
  algunos nombres propios con mayúscula (`uruguay` → `Uruguay`). Lleva
  `quitar_urls`, `quitar_menciones` y `quitar_puntuacion` en `false` para no
  tocar nada más.
- `expand_slang` con `jergas_lemas_es.csv`, **después** de lematizar (ver
  "Listas para el ruido de redes").
- Stopwords en español y en inglés (el corpus tiene fragmentos en inglés),
  las de redes y las muletillas.

```yaml
pipeline:
  name: '1. Bolsa de palabras: LDA, BTM, GSDMM, ETM'
  steps:
  - modulo: clean_noise
    quitar_urls: true
    quitar_menciones: true
    quitar_puntuacion: true
    quitar_simbolos: true
    minusculas: true
    fecha_hora: borrar
    digitos: borrar
    hashtags_libreria: camelcase
    emoji_accion: borrar
    emoji_libreria: emoji
  - modulo: normalize_repetitions
    risas: borrar
  - modulo: expand_slang
    archivo: tildes_es.csv
  - modulo: expand_slang
    archivo: jergas_es.csv
  - modulo: lemmatize
    libreria: simplemma
    idioma: es
  - modulo: clean_noise
    quitar_urls: false
    quitar_menciones: false
    quitar_puntuacion: false
    minusculas: true
  - modulo: expand_slang
    archivo: jergas_lemas_es.csv
  - modulo: delete_stopwords
    archivo: spanish.txt
  - modulo: delete_stopwords
    archivo: english.txt
  - modulo: delete_stopwords
    archivo: spanish_redes.txt
  - modulo: delete_stopwords
    archivo: spanish_muletillas.txt
```

Ejemplo:

| Entrada | Salida |
| --- | --- |
| `El 20/09/2026 a las 14:30 juega Peñarol, vamos todos! #VamosManya https://x.com/a` | `jugar peñarol manya` |
| `@steppenwolf los chiquilines estaban corriendo por las canchas tmb` | `chiquilín correr cancha` |
| `Noooo jajajaja 😂 en este pais morfamos re bien &#x200B; • 3 veces x dia` | `país comer día` |

> Limitaciones conocidas de `simplemma`: devuelve algunos nombres propios con
> mayúscula (`uruguay` → `Uruguay`; lo resuelve el segundo `clean_noise`) y
> tiene lemas equivocados (`sale` → `salar`); los más frecuentes se corrigen
> en `jergas_lemas_es.csv`.

### 2. Embeddings: BERTopic

Para modelos que leen oraciones con un modelo de embeddings: se saca el
ruido, sin lematizar ni pasar a minúsculas.

- `clean_noise` con la variante "embeddings": saca URLs, menciones,
  puntuación, símbolos e invisibles (`quitar_simbolos`), fechas, horas,
  números y emojis; **no** pasa a minúsculas (los modelos de embeddings usan
  esa señal). En la primera versión cada emoji se cambiaba por su
  descripción, y `cara`, `llorando`, `corazón` y `risa` quedaban entre las
  palabras más frecuentes del corpus.
- `normalize_repetitions` con `risas: borrar`.
- `expand_slang` con `tildes_es.csv` y con `jergas_es.csv`, para que el
  modelo de embeddings reciba palabras que conoce (`pais` → `país`, `xq` →
  `porque`).
- Stopwords en español, en inglés, las de redes y las muletillas, como el
  pipeline de embeddings que está cargado en la base. **Sin** lematización.

```yaml
pipeline:
  name: '2. Embeddings: BERTopic'
  steps:
  - modulo: clean_noise
    quitar_urls: true
    quitar_menciones: true
    quitar_puntuacion: true
    quitar_simbolos: true
    fecha_hora: borrar
    digitos: borrar
    hashtags_libreria: camelcase
    emoji_accion: borrar
    emoji_libreria: emoji
  - modulo: normalize_repetitions
    risas: borrar
  - modulo: expand_slang
    archivo: tildes_es.csv
  - modulo: expand_slang
    archivo: jergas_es.csv
  - modulo: delete_stopwords
    archivo: spanish.txt
  - modulo: delete_stopwords
    archivo: english.txt
  - modulo: delete_stopwords
    archivo: spanish_redes.txt
  - modulo: delete_stopwords
    archivo: spanish_muletillas.txt
```

Ejemplo:

| Entrada | Salida |
| --- | --- |
| `El 20/09/2026 a las 14:30 juega Peñarol, vamos todos! #VamosManya https://x.com/a` | `juega Peñarol Manya` |
| `@steppenwolf los chiquilines estaban corriendo por las canchas tmb` | `chiquilines corriendo canchas` |
| `Noooo jajajaja 😂 en este pais morfamos re bien &#x200B; • 3 veces x dia` | `país morfamos día` |

> `jergas_es.csv` deja afuera a propósito las abreviaturas ambiguas (`pa`,
> que también es la exclamación uruguaya, o `x`, que también es la red
> social): el criterio está en el docstring de `steps/expand_slang.py`.

### 3. LLM

Para modelos LLM: un LLM entiende mejor el mensaje original que cualquier versión limpiada, así que
no se transforma nada. Existe como pipeline para que el run tenga un `id_pp`
y los textos queden en `message_versions` como los de los otros modelos.

```yaml
pipeline:
  name: 3.1. LLM
  steps:
  - modulo: identity
```

```yaml
pipeline:
  name: 3.2. LLM
  steps:
  - modulo: clean_noise
    quitar_urls: true
    quitar_menciones: true
    quitar_puntuacion: false
    quitar_simbolos: false
    minusculas: false
    fecha_hora: etiquetar
    digitos: etiquetar
    hashtags_libreria: camelcase
    emoji_accion: etiquetar
    emoji_formato: texto
    emoji_libreria: emoji
```

### Qué cambió respecto de la primera versión

La primera versión de los pipelines 1 y 2 (los que ya procesaron lo que está
en `message_versions`) dejaba pasar ruido que las listas no cubrían. La tabla
compara las dos versiones sobre los mismos 10.863 mensajes (1 de cada 300),
contando ocurrencias de cada tipo de token en la salida. Medido en octubre de
2026:

| Tipo de token | Bolsa de palabras: antes | después | Embeddings: antes | después |
| --- | --- | --- | --- | --- |
| Emojis como token (`emoji_...`) | 3.849 | 0 | (como texto) | 0 |
| Números | 1 | 1 | 4.534 | 1 |
| Con mayúscula tras `lemmatize` | 1.614 | 0 | — | — |
| Sin tilde, con la versión con tilde en el vocabulario | 1.902 | 299 | 4.803 | 1.880 |
| Risas | 638 | 0 | 637 | 0 |
| Letras repetidas | 327 | 3 | 337 | 3 |
| Etiquetas (`etq_hora`, `etq_fecha`) | 196 | 0 | 0 | 0 |
| Símbolos e invisibles | 190 | 0 | 173 | 0 |
| Mensajes que quedan vacíos | 162 | 260 | 102 | 195 |
| Tokens distintos | 18.133 | 16.726 | 34.652 | 32.287 |

- Las letras repetidas que quedan son números romanos (`xviii`).
- Quedan más mensajes vacíos porque había mensajes que eran sólo emojis o
  risas.
- En embeddings siguen quedando palabras sin tilde: sin lematizar, `paso` y
  `pasó` son dos palabras válidas, y `tildes_es.csv` no las toca.
- Borrar los dígitos parte los tokens que los llevan pegados (`ak47` → `ak`,
  `covid19` → `covid`).
- Lo que no se arregla acá, porque no es de preprocesamiento sino de qué
  mensajes entran al corpus: los posts con formato fijo que resumen noticias
  y los comentarios de un canal de gaming (5% de la muestra).

## Agregar un paso nuevo

1. Crear `steps/mi_paso.py` con la firma `(text: str, params: dict) -> str`
   decorada con `@step("mi_paso")`.
2. Sumar `from . import mi_paso` a la lista de imports al final de
   `steps/__init__.py` (si no se importa, el decorador nunca corre y el
   registro no lo ve).
3. Dar de alta la fila correspondiente en la tabla `preprocessing` (ver
   sección siguiente).

## Alta de pasos en el catálogo (SQL)

En una base nueva, los pasos que existen en código (`identity`, `clean_noise`,
`normalize_repetitions`, `delete_stopwords`, `normalize_orthography`,
`dictionary_filter`, `lemmatize`, `expand_slang`) no tienen fila en la tabla `preprocessing`. Las
sentencias de abajo los dan de alta, usando como referencia el modelo ORM:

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

### Pasos de los pipelines recomendados

Las filas que usa la segunda versión de los pipelines 1 y 2 (ver "Pipelines
recomendados") y que todavía no están en el catálogo. Las de stopwords en
español, inglés y redes y la de `jergas_es.csv` son las de arriba. Después de
cargarlas, cada pipeline se arma desde el frontend con los pasos en el orden
de su bloque YAML.

```sql
-- clean_noise: variante restrictiva para bolsa de palabras. Como la 2.0.0
-- pero sin dejar etiquetas: borra fechas/horas, números y emojis, y saca
-- símbolos e invisibles.
INSERT INTO preprocessing (name_p, date_p, desc_p, version_p, params_p)
VALUES (
    'Limpieza de ruido (bolsa de palabras)',
    CURRENT_TIMESTAMP,
    'Saca URLs, menciones, puntuación, símbolos e invisibles, fechas/horas, números y emojis; pasa a minúsculas y separa hashtags por mayúsculas (#TodoEstaBien -> todo esta bien). No deja etiquetas. Pensada para LDA/BTM.',
    '3.0.0',
    '{"modulo": "clean_noise", "quitar_urls": true, "quitar_menciones": true, "quitar_puntuacion": true, "quitar_simbolos": true, "minusculas": true, "fecha_hora": "borrar", "digitos": "borrar", "hashtags_libreria": "camelcase", "emoji_accion": "borrar", "emoji_libreria": "emoji"}'
);

-- clean_noise: variante restrictiva para embeddings. Igual que la de bolsa
-- de palabras pero sin pasar a minúsculas.
INSERT INTO preprocessing (name_p, date_p, desc_p, version_p, params_p)
VALUES (
    'Limpieza de ruido (embeddings)',
    CURRENT_TIMESTAMP,
    'Saca URLs, menciones, puntuación, símbolos e invisibles, fechas/horas, números y emojis, y separa hashtags por mayúsculas. No pasa a minúsculas. Pensada para BERTopic.',
    '3.0.0',
    '{"modulo": "clean_noise", "quitar_urls": true, "quitar_menciones": true, "quitar_puntuacion": true, "quitar_simbolos": true, "fecha_hora": "borrar", "digitos": "borrar", "hashtags_libreria": "camelcase", "emoji_accion": "borrar", "emoji_libreria": "emoji"}'
);

-- clean_noise: sólo minúsculas, para después de lematizar.
INSERT INTO preprocessing (name_p, date_p, desc_p, version_p, params_p)
VALUES (
    'Minúsculas (después de lematizar)',
    CURRENT_TIMESTAMP,
    'Sólo pasa a minúsculas, sin sacar nada: simplemma devuelve algunos nombres propios con mayúscula (uruguay -> Uruguay). Va después de la lematización.',
    '1.0.0',
    '{"modulo": "clean_noise", "quitar_urls": false, "quitar_menciones": false, "quitar_puntuacion": false, "minusculas": true}'
);

-- normalize_repetitions: letras estiradas y risas.
INSERT INTO preprocessing (name_p, date_p, desc_p, version_p, params_p)
VALUES (
    'Normalización de repeticiones (sin risas)',
    CURRENT_TIMESTAMP,
    'Colapsa las letras repetidas 3 veces o más (noooo -> no, holaaa -> hola) y saca las risas (jajaja, jeje, xd). Va antes de las jergas y las stopwords.',
    '1.0.0',
    '{"modulo": "normalize_repetitions", "risas": "borrar"}'
);

-- expand_slang: repone tildes con hardware/tildes_es.csv. Va antes de
-- lematizar y de sacar stopwords.
INSERT INTO preprocessing (name_p, date_p, desc_p, version_p, params_p)
VALUES (
    'Corrección de tildes',
    CURRENT_TIMESTAMP,
    'Repone la tilde de las palabras que en el corpus aparecen sobre todo con ella (pais -> país, futbol -> fútbol), según hardware/tildes_es.csv.',
    '1.0.0',
    '{"modulo": "expand_slang", "archivo": "tildes_es.csv"}'
);

-- expand_slang: jergas que reaparecen al lematizar y lemas equivocados de
-- simplemma, con hardware/jergas_lemas_es.csv. Va después de lematizar.
INSERT INTO preprocessing (name_p, date_p, desc_p, version_p, params_p)
VALUES (
    'Expansión de jergas (después de lematizar)',
    CURRENT_TIMESTAMP,
    'Expande las jergas que la lematización vuelve a generar (morfamos -> morfar -> comer) y corrige lemas equivocados (salar -> salir), según hardware/jergas_lemas_es.csv.',
    '1.0.0',
    '{"modulo": "expand_slang", "archivo": "jergas_lemas_es.csv"}'
);

-- delete_stopwords: muletillas, saludos y voseo, usando
-- hardware/spanish_muletillas.txt. Va después de la de redes.
INSERT INTO preprocessing (name_p, date_p, desc_p, version_p, params_p)
VALUES (
    'Eliminación de stopwords (muletillas)',
    CURRENT_TIMESTAMP,
    'Saca saludos, voseo, muletillas e interjecciones (hola, vos, tipo, claro, che), según hardware/spanish_muletillas.txt.',
    '1.0.0',
    '{"modulo": "delete_stopwords", "archivo": "spanish_muletillas.txt"}'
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

-- clean_noise: variante que etiqueta en vez de borrar. Saca URLs y menciones,
-- reemplaza fechas/horas, números y emojis por etiquetas, y separa hashtags
-- por mayúsculas.
INSERT INTO preprocessing (name_p, date_p, desc_p, version_p, params_p)
VALUES (
    'Limpieza de ruido (etiquetado)',
    CURRENT_TIMESTAMP,
    'Saca URLs y menciones. Reemplaza fechas/horas por etq_fecha/etq_hora, números por etq_num y emojis por su descripción en español. Separa hashtags por mayúsculas (camelcase). No saca puntuación ni símbolos ni pasa a minúsculas.',
    '3.0.0',
    '{"modulo": "clean_noise", "quitar_urls": true, "quitar_menciones": true, "quitar_puntuacion": false, "quitar_simbolos": false, "minusculas": false, "fecha_hora": "etiquetar", "digitos": "etiquetar", "hashtags_libreria": "camelcase", "emoji_accion": "etiquetar", "emoji_formato": "texto", "emoji_libreria": "emoji"}'
);

```

> La base es MariaDB: la columna `JSON` es un alias de `LONGTEXT` con un
> `CHECK (JSON_VALID(...))`, así que el literal de texto de `params_p` se
> inserta tal cual, sin `CAST`. Si el JSON está mal formado, el `INSERT`
> falla por ese `CHECK`.

## Dependencias

Todo está en `requirements.txt`: son librerías livianas y ninguna necesita
GPU. Las dependencias pesadas (torch, transformers) ya no son de este
paquete: las usa el modelo de tópicos LLM y están en
`lib/nlp_processor/requirements-bertopic.txt`.

Cada paso importa sus librerías de forma perezosa
(adentro de la función, no al tope del archivo), así que no hace falta tener
instaladas las de todos los pasos para poder importar `preprocessing`; sólo
hacen falta las del/de los paso(s) que efectivamente se vaya a correr:

- `identity`, `delete_stopwords`, `dictionary_filter`, `expand_slang`,
  `normalize_repetitions` — sólo librería estándar.
- `normalize_orthography` — `pyspellchecker` y/o `autocorrect`, según
  `libreria`.
- `clean_noise` — `emoji` y/o `demoji`, según `emoji_libreria` (el bloque de
  emojis corre siempre, con `"emoji"` por default; ninguna de las dos
  descarga nada en tiempo de ejecución). Con `hashtags_libreria:
  "wordninja"`, además `wordninja`; `"camelcase"` no necesita nada.
- `lemmatize` — `simplemma`.
