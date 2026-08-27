# nlp_processor

**Pendiente.** Librería, no contenedor: la importa `orchestrators/processing`.

Se encarga de la limpieza de texto, los embeddings y la generación de tópicos.

## Dónde encaja

`orchestrators/processing` ya tiene el ciclo entero: consume la tabla `run` como
cola, toma la primera corrida en `READY`, la marca `RUNNING` y la cierra con su
resultado. Lo único que falta es el ejecutor — hoy es un stub que loguea y
espera cinco segundos.

Cuando esta librería exista, ese ejecutor va a despachar según lo que traiga el
run:

| | |
|---|---|
| `id_mdl IS NULL` | corrida de sólo preprocesamiento |
| `id_mdl` con valor | corrida de modelo |
| `id_ss` | contra qué snapshot corre; en NULL, contra todo el corpus |
| `params_r` | el resto de la configuración, incluido el rango de fechas |

El filtro del snapshot (`WHERE id_m <= max_id_m_ss`) todavía no está escrito en
`crud.py`: se suma cuando haya un ejecutor que lo llame.

## Cómo se modela el preprocesamiento

El schema dejó de tener una única "versión de stop words" opaca. Ahora son tres
tablas:

| Tabla | Qué guarda |
|---|---|
| `preprocessing` | Catálogo de pasos, versionados de a uno. `params_p` (JSON) lleva lo que ese paso necesita para correr. |
| `preprocessing_pipeline` | Una composición nombrada de pasos. Es una receta. |
| `pipeline_sequence` | Qué pasos tiene cada receta y en qué orden (`order_ps`). |

Un mismo paso entra en varios pipelines sin duplicar sus parámetros. Si cambia
la configuración de un paso, se crea uno nuevo con otra `version_p` en vez de
pisar el anterior: así las corridas viejas siguen apuntando al que realmente
usaron.

`message_versions.id_pp` dice con qué pipeline se generó cada texto limpio, y
`run.id_pp` con cuál corrió cada ejecución del modelo.

## Tapón conocido

**Las listas de palabras siguen fuera de la base.** El modelo nuevo versiona la
*configuración* del preprocesamiento, no su contenido: `params_p` guarda la
referencia al diccionario, no el diccionario. Antes de la primera corrida en
serio hay que definir dónde viven esos archivos y cómo se anclan desde
`params_p` — con una versión, un hash o un commit. Si `params_p` apunta a un
archivo que cambia sin dejar rastro, dos corridas con el mismo `id_pp` dejan de
ser comparables y nada en la base lo indica.

## Escala

Hay **12.506.371** mensajes y solo 152.313 versiones limpias, todas provenientes
de una limpieza anterior al versionado (el pipeline `legacy-preclean`, cuyos
pasos y parámetros no quedaron documentados). Ningún embedding está calculado
todavía.

La primera pasada no es un trabajo nocturno, es un backfill.

## Al escribir versiones nuevas

`message_versions.date_mv` registra cuándo se procesó **ese** mensaje con **ese**
pipeline, y es lo que usa `crud._ultima_version_limpia()` para resolver cuál es
la versión más reciente. La fecha no puede salir del pipeline: el mismo pipeline
se aplica a distintos conjuntos de mensajes en distintos momentos.
