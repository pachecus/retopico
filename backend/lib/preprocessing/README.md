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
| `clean_noise` | Saca URLs, menciones, emojis y puntuación. | `quitar_urls`, `quitar_menciones`, `quitar_emojis`, `quitar_puntuacion` (bool, default `true` cada uno). |
| `delete_stopwords` | Saca stopwords según una lista en `hardware/`. | `archivo` (obligatorio): `"spanish.txt"` o `"english.txt"`. |
| `normalize_orthography` | Corrige ortografía palabra por palabra. | `libreria` (obligatorio): `"spellchecker"` o `"autocorrect"`. `idioma` (default `"es"`). |
| `dictionary_filter` | Placeholder, todavía no implementado (se comporta como `identity`). | Ninguno por ahora. |

> **Nota sobre `normalize_orthography` con `autocorrect`:** para idiomas que
> no trae embebidos, esta librería descarga el diccionario la primera vez
> desde una URL externa. Si el contenedor del orquestador no tiene salida a
> internet, instanciarla para `"es"` falla. Confirmar esto en el entorno real
> antes de usar `"autocorrect"` en producción; `"spellchecker"` no tiene esta
> dependencia porque empaqueta sus diccionarios.

## Agregar un paso nuevo

1. Crear `steps/mi_paso.py` con la firma `(text: str, params: dict) -> str`
   decorada con `@step("mi_paso")`.
2. Sumar `from . import mi_paso` a la lista de imports al final de
   `steps/__init__.py` (si no se importa, el decorador nunca corre y el
   registro no lo ve).
3. Dar de alta la fila correspondiente en la tabla `preprocessing` (ver
   sección siguiente).

## Alta de pasos en el catálogo (SQL)

Los cinco pasos que ya existen en código (`identity`, `clean_noise`,
`delete_stopwords`, `normalize_orthography`, `dictionary_filter`) todavía no
tienen fila en la tabla `preprocessing`. Las sentencias de abajo los dan de
alta, usando como referencia el modelo ORM:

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

-- clean_noise: limpieza de ruido superficial (URLs, menciones, emojis, puntuación).
INSERT INTO preprocessing (name_p, date_p, desc_p, version_p, params_p)
VALUES (
    'Limpieza de ruido superficial',
    CURRENT_TIMESTAMP,
    'Saca URLs, menciones (@usuario), emojis y puntuación del texto. Cada tipo de ruido se puede desactivar por separado.',
    '1.0.0',
    '{"modulo": "clean_noise", "quitar_urls": true, "quitar_menciones": true, "quitar_emojis": true, "quitar_puntuacion": true}'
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
```

> Ajustar la sintaxis del literal JSON de `params_p` según el motor de base
> de datos (Postgres acepta el cast implícito de un string a `json`/`jsonb`;
> otros motores pueden requerir `CAST(... AS JSON)` o un tipo `JSON_OBJECT`).

## Dependencias

Ver `requirements.txt`. `pyspellchecker` y `autocorrect` sólo hacen falta
para `normalize_orthography`; el resto de los pasos usa únicamente la
librería estándar.
