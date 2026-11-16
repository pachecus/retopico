# lib/resultado_modelo

[← Volver al índice](../../../README.md#mapa-de-la-documentación)

El formato en archivos del resultado de un modelo de tópicos. Es el puente entre
el cluster y la base: [`cluster_modeling`](../../orchestrators/cluster/cluster_modeling/README.md)
escribe una carpeta con este formato, y la API la lee para cargar el resultado
en la base.

Escritor y lector viven juntos, en el mismo archivo, para que no puedan
divergir.

## Por qué es un paquete aparte

Usa sólo la librería estándar, a propósito. Lo escribe el ejecutor del cluster,
que tiene [`lib/nlp_processor`](../nlp_processor/README.md), numpy y torch; pero lo lee la API, cuya imagen no
tiene nada de eso. Si viviera dentro de `nlp_processor`, la API no podría
importarlo.

## La carpeta de resultado

```
<directorio>/
    manifest.json     qué se corrió, sobre qué, con qué versiones, cuánto tardó
    topics.json       un objeto por tópico
    assignments.csv   id,topic_idx,score — un documento por fila
```

**`manifest.json` se escribe último.** Una carpeta sin manifiesto, o con
`"completo": false`, es una corrida que no terminó y no se importa. Por lo
mismo, al volver a escribir sobre una carpeta que ya tenía uno, el manifiesto
viejo se borra primero: mientras se escriben los otros archivos, la carpeta no
tiene que parecer completa.

Los archivos se escriben a un temporal y se renombran al final, así que un corte
a mitad de la escritura no deja un archivo a medias con el nombre definitivo.

### `topics.json`

Una lista con un objeto por tópico:

| Campo | Qué es |
|---|---|
| `topic_idx` | El índice del tópico dentro del modelo. Puede ser `-1`. |
| `name` | El nombre legible, si el modelo da uno. |
| `keywords` | Las palabras clave, como pares `[palabra, peso]`. |
| `is_outlier` | Si es el grupo de documentos sin tópico. |

### `assignments.csv`

Una fila por documento, con encabezado `id,topic_idx,score`. El `id` es el
`id_m` del mensaje. El `score` es el que da el modelo, y no se compara entre
modelos distintos.

### `manifest.json`

Quien escribe pasa lo que quiera dejar registrado —el modelo, la entrada, el
host, las versiones, los tiempos— y `escribir_salida` le agrega los campos que
el lector necesita:

| Campo | Qué es |
|---|---|
| `formato` | La versión del formato. Hoy, `1`. |
| `completo` | `true` cuando terminó de escribirse. |
| `documentos` | Cuántas asignaciones hay. |
| `topicos` | Cuántos tópicos hay. |
| `outliers` | Cuántos documentos quedaron en el tópico `-1`. |

## Cómo se usa

```python
from lib.resultado_modelo import escribir_salida, leer_salida

escribir_salida(directorio, topicos, ids, topic_idx, scores, manifiesto)

salida = leer_salida(directorio)
salida.manifiesto, salida.topicos, salida.asignaciones
```

`topicos` va en el formato que devuelve `get_topics()` de un modelo de
`lib/nlp_processor`: `topic_id`, `words` y, si vienen, `name` e `is_outlier`.
`leer_salida` devuelve lo mismo, así que el importador puede guardarlo con la
misma función que usa el orquestador local.

## Lo que se valida

Al escribir, `escribir_salida` lanza `ValueError` si las tres secuencias de
asignaciones no tienen el mismo largo, o si alguna usa un tópico que no está
declarado.

Al leer, `leer_salida` lanza `ErrorDeSalida` si falta el manifiesto, si la
corrida no está completa, si el formato no es el esperado o si los archivos no
son consistentes entre sí. Un resultado que no pasa no se importa.
