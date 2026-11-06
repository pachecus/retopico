# prompts_llm

[← Volver al índice](../../../README.md#mapa-de-la-documentación)

Los prompts del modelo de tópicos LLM (`lib/nlp_processor/models/llm.py`). Viven en
archivos y no en el código porque cambian mucho más que el método: se crean, se
eligen y se borran desde el front.

## Dónde están

```
backend/lib/prompts_llm/
├── __init__.py      # listar, leer, validar, crear, borrar, renderizar
└── catalogo/        # un <id>.yaml por prompt — NO se versiona en git
```

Los prompts se comparten por fuera del repo (Drive). Para sumar uno, se copia su
`.yaml` a `catalogo/` o se importa desde la página Prompts, que también los baja
(`GET /prompts/{id}/yaml`). La API y el orquestador montan `./backend/lib`, así
que lo ven sin reiniciar nada.

| Prompt | Para qué | Corridas de exp1 |
|---|---|---|
| `topicgpt-zero-shot-exp1-sin-palabras-clave` | **El recomendado**, con `palabras_clave: log_odds` en la instancia (ver el README de `nlp_processor/models`, sección 5). TopicGPT zero-shot que no le pide palabras clave al LLM. | 420 a 423 (y 424 a 427, copias con c-TF-IDF) |
| `topicgpt-zero-shot-exp1-palabras-textuales` | Mismas consignas, pero pide palabras clave copiadas de los mensajes en el descubrimiento. | 416 a 419 |
| `topicgpt-en-espanol` | Los prompts iniciales, few-shot; el LLM escribe 5 a 10 palabras clave al consolidar. Es el que el front preselecciona, por ser el más viejo del catálogo. | 413 a 415 |

En exp1 (Gemma 4 E4B y E2B, en exp1.1 y exp1.2) ganó el primero:
mejor C_V en las cuatro configuraciones (0,43 a 0,50, contra 0,28 a 0,35 de los
otros dos), NPMI muy superior y la misma velocidad de asignación.

El cluster no tiene el catálogo: al exportar una corrida, la API manda el prompt
completo dentro de los parámetros de la instancia, en lugar del id.

## Formato

Un prompt es para una **estrategia**: la forma del proceso, que define qué
pedidos se le hacen al LLM y en qué orden. Trae una fase por cada pedido distinto
de su estrategia, y se elige como un juego porque las fases están acopladas (en
TopicGPT, la consolidación espera lo que produce el descubrimiento). El contrato
de cada estrategia (sus fases y variables) está en `ESTRATEGIAS`, en
`__init__.py`.

```yaml
id: topicgpt-en-espanol        # sale del nombre; es también el nombre del archivo
nombre: TopicGPT en español
descripcion: ...
basado_en: null                # id del prompt del que salió, si se creó a partir de otro
creado: '2026-10-06T17:16:10'
estrategia: topicgpt
fases:
  descubrimiento:
    consigna: |-
      ... {topicos} ... {mensajes} ...
    ejemplos:                  # de 0 a N; [] es zero-shot
    - entrada: |-
        ...
      respuesta: '{"topics": [...]}'
  consolidacion:   { consigna, ejemplos }
  asignacion:      { consigna, ejemplos }
```

### Variables de cada consigna (estrategia `topicgpt`)

| Fase | Variables obligatorias | Qué se pone |
|---|---|---|
| `descubrimiento` | `{topicos}`, `{mensajes}` | Los tópicos encontrados hasta ese lote (`- nombre: descripción`) y los mensajes numerados (`[1] ...`). |
| `consolidacion` | `{candidatos}`, `{k}` | Los candidatos con en cuántos lotes aparecieron (`- nombre (3): descripción`) y el máximo de tópicos finales. |
| `asignacion` | `{topicos}` (o una alternativa), `{otros}`, `{mensajes}` | Los tópicos finales numerados desde 1, el nombre del tópico de descarte (`Otros`, que es el 0) y los mensajes numerados. |

#### Palabras clave sacadas de los mensajes

Por defecto las palabras clave las escribe el LLM en la consolidación, que no ve
los mensajes: las inventa. Para que sean palabras que aparecen en el corpus:

1. En el **descubrimiento**, pedir `"keywords"` en cada tópico, copiadas de los
   mensajes. Se guardan sólo las que aparecen tal cual (sin distinguir
   mayúsculas, como palabra completa) en el lote que vio el LLM; las demás se
   descartan y se cuentan en el log (`llm_discovery_keywords`).
2. En la **consolidación**, pedir `"candidatos": [...]` en cada tópico final, con
   los nombres de los candidatos que une. Sus palabras clave pasan a ser las de
   esos candidatos, con en cuántos lotes apareció cada una como peso. Lo que el
   LLM escriba en `keywords` se ignora.

Si la consolidación no trae `candidatos`, o los candidatos no tienen palabras,
el tópico se queda con las del LLM (es lo que pasa con los prompts anteriores).
Qué candidatos unió cada tópico queda en `estado_["fusiones"]` del modelo. En
`topicgpt_con_refinamiento`, los tópicos refinados heredan las palabras de los
tópicos que mantienen o reemplazan, y uno nuevo se queda con las suyas que
aparecen en los mensajes de "Otros" que vio.

#### Qué ve el LLM de cada tópico al asignar

La consigna de `asignacion` elige con qué variable se muestran los tópicos:

| Variable | Cada tópico se ve como |
|---|---|
| `{topicos}` | `3. Nombre: descripción` |
| `{topicos_con_palabras}` | `3. Nombre: descripción (palabras: a, b, c)` |
| `{topicos_solo_palabras}` | `3. Nombre (palabras: a, b, c)` |

Se muestran hasta 10 palabras por tópico. Un tópico sin palabras clave se ve con
su descripción. Vale para la fase `asignacion` de todas las estrategias, salvo
`lista_fija`, cuyos temas no tienen palabras clave. La página Prompts marca
`{topicos}` como faltante si se usa una alternativa, pero se guarda igual: la
validación (`ALTERNATIVAS`, en `__init__.py`) las acepta.

### Variables de cada consigna (estrategia `una_pasada`)

Descubre y asigna en el mismo pedido, sobre todo el corpus, sin consolidar.

| Fase | Variables obligatorias | Qué se pone |
|---|---|---|
| `descubrir_y_asignar` | `{topicos}`, `{mensajes}`, `{k}` | Los tópicos encontrados hasta ese lote, numerados desde 1; los mensajes numerados, y el máximo sugerido de tópicos (no se recorta: si el LLM propone más, quedan todos). |
| `asignacion` | `{topicos}`, `{otros}`, `{mensajes}` | Igual que en `topicgpt`: se usa para inferir sobre datos nuevos. |

### Variables de cada consigna (estrategia `etiquetar_y_agrupar`)

Le pone un título libre a cada mensaje y después agrupa los títulos en como
máximo K tópicos.

| Fase | Variables obligatorias | Qué se pone |
|---|---|---|
| `etiquetado` | `{mensajes}` | Los mensajes numerados. Devuelve `{"<n°>": "<título corto>"}`. |
| `agrupacion` | `{etiquetas}`, `{k}` | Los títulos distintos con cuántos mensajes tiene cada uno (`- título (3)`, los 300 más frecuentes) y el máximo de tópicos. Cada tópico devuelto lleva `"etiquetas": [...]` con los títulos que agrupa, escritos igual. |
| `asignacion` | `{topicos}`, `{otros}`, `{mensajes}` | Igual que en `topicgpt`: para los mensajes cuyo título no quedó en ningún tópico, y para inferir. |

### Variables de cada consigna (estrategia `lista_fija`)

No descubre: clasifica contra una lista escrita en el prompt.

| Fase | Variables obligatorias | Qué se pone |
|---|---|---|
| `temas` | (ninguna) | La consigna **es** la lista: un tema por línea, `Nombre: descripción` (o sólo `Nombre`; se aceptan viñetas). No se le manda al LLM. |
| `asignacion` | `{topicos}`, `{otros}`, `{mensajes}` | Igual que en `topicgpt`. |

### Variables de cada consigna (estrategia `topicgpt_con_refinamiento`)

Las fases de `topicgpt`, más:

| Fase | Variables obligatorias | Qué se pone |
|---|---|---|
| `refinamiento` | `{temas}`, `{otros_ejemplos}`, `{k}` | Cada tópico con cuántos mensajes quedaron en él (`- nombre (12 mensajes): descripción`), hasta 30 mensajes de "Otros" numerados y el máximo de tópicos. Cada tópico devuelto lleva `"reemplaza": [...]` con los tópicos anteriores que absorbe. |

### Variables de cada consigna (estrategia `agrupar_y_nombrar`)

Los grupos salen de los embeddings (KMeans); el LLM sólo los nombra. La
instancia necesita `embeddings`.

| Fase | Variables obligatorias | Qué se pone |
|---|---|---|
| `nombrar` | `{mensajes}` | Los mensajes más cercanos al centro de un grupo. Devuelve `{"name", "description", "keywords"}` para ese grupo. |

Solo se reemplazan esas variables: un JSON de ejemplo dentro de la consigna se
escribe tal cual, sin escapar llaves.

### Qué tiene que pedir cada consigna

El modelo lee la respuesta como JSON. La forma que espera de cada fase está en
`FASES_INFO` (`__init__.py`), y la página Prompts la muestra debajo de cada
consigna. Si una consigna pide otra forma, el modelo no la entiende y todo
termina en "Otros".

### Ejemplos

Cada fase lleva de 0 a N casos resueltos, en texto libre: `entrada` y
`respuesta` (JSON válido). Sin ejemplos es zero-shot, con uno one-shot, con más
few-shot: cuántos conviene es parte de lo que se experimenta. Se le muestran al
LLM después de la consigna, en un bloque "Ejemplo 1 / Entrada / Respuesta", con
**cualquier modelo**. Un modelo base (`prompt_format: completion`) los necesita
más que uno instruct: sigue mucho mejor un ejemplo que una consigna.

Cada ejemplo alarga todos los pedidos de su fase, y en CPU eso es tiempo.

Conviene que los ejemplos no se parezcan a los datos reales (otros temas, otra
cantidad de mensajes). Un modelo chico a veces copia la respuesta de un ejemplo,
tal cual o completando el resto del lote con "Otros". Cuando la respuesta se ve
así, se vuelve a pedir sin ejemplos y queda en el log como `llm_copied_example`.

## Inmutables

Un prompt no se edita. "Modificar" uno es crear otro, que guarda en `basado_en` de
cuál salió, y `crear` se niega a pisar un id existente. Así un run siempre se puede
rastrear al texto exacto con el que corrió. Además, el modelo guarda el prompt
completo en su `.pkl`: la inferencia usa el mismo texto que el entrenamiento aunque
el archivo se borre después.

Se puede borrar un prompt solo si ninguna instancia lo usa. Ese chequeo lo hace la
API, que tiene la base; `borrar` solo borra el archivo.

## Dependencias

Solo la librería estándar y PyYAML, a propósito: lo importa la API, cuya imagen no
tiene torch ni numpy. PyYAML está en `lib/nlp_processor/requirements.txt` y en las
de la API y el cluster, todas en la misma versión.
