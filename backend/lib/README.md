# lib

[← Volver al índice](../../README.md#mapa-de-la-documentación)

Las librerías compartidas del backend. Ninguna es un servicio: la API y los
orquestadores las importan en su propio proceso.

| Librería | Qué hace | Quién la importa |
|---|---|---|
| [`db_manager/`](db_manager/README.md) | El único acceso a la base: modelos, migraciones y todas las lecturas y escrituras. | La API, los dos orquestadores y `collectors`. |
| [`collectors/`](collectors/README.md) | Un recolector por red social, sobre una base común. | El orquestador de recolección. |
| [`preprocessing/`](preprocessing/README.md) | Los pasos de limpieza de texto que se encadenan en un pipeline. | El orquestador de procesamiento y [`cluster_preprocessing`](../orchestrators/cluster/cluster_preprocessing/README.md). |
| [`nlp_processor/`](nlp_processor/README.md) | Los modelos de tópicos (BTM, BDP, BERTopic, LDA, GSDMM, ETM, LLM) y el cálculo de embeddings. | El orquestador de procesamiento y [`cluster_modeling`](../orchestrators/cluster/cluster_modeling/README.md). |
| [`prompts_llm/`](prompts_llm/README.md) | Los prompts del modelo LLM: un YAML por prompt en `catalogo/`, fuera de git. Los lista, lee, valida, crea y borra. | El modelo LLM de `nlp_processor` y la API, que los sirve al frontend. |
| [`evaluation/`](evaluation/README.md) | Las métricas de calidad sobre los tópicos de un run. | El orquestador de procesamiento. |
| [`joblog/`](joblog/README.md) | El log de cada corrida, en JSON Lines, y el progreso que se calcula de él. | Los orquestadores, los ejecutores del cluster y la API, que lo sirve al frontend. |
| [`dominio/`](dominio/README.md) | Las reglas que comparten todos: los estados de una tarea, las claves de `params_r` y si una instancia deriva hilos. | `db_manager`, `nlp_processor`, `topic_evolution`, la API y los orquestadores. |
| [`resultado_modelo/`](resultado_modelo/README.md) | El formato en archivos del resultado de un modelo corrido en el cluster. | `cluster_modeling`, que lo escribe, y la API, que lo lee. |

## Qué depende de qué

Casi todas son independientes entre sí, y eso es a propósito: `preprocessing`,
`nlp_processor` y `evaluation` no saben nada de la base. Trabajan con datos en
memoria, y es el orquestador el que lee de `db_manager`, les pasa los datos y
guarda lo que devuelven. Por eso las mismas librerías sirven en el cluster,
donde no hay base.

La excepción es `collectors`, que sí importa `db_manager`: guarda los mensajes y
avanza sus marcas en la misma transacción.

`dominio` es la otra excepción, al revés: no importa a nadie y la importan casi todas.

`dominio`, `resultado_modelo` y `joblog` usan sólo la librería estándar, y `prompts_llm` además PyYAML. Lo necesitan
porque los lee la API, cuya imagen no tiene numpy ni torch.

Cada librería tiene su propio `requirements.txt`, que instala el Dockerfile del
servicio que la usa. Así las dependencias no se repiten ni se desincronizan.
