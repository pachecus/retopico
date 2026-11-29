# orchestrators

[← Volver al índice](../../README.md#mapa-de-la-documentación)

Los procesos que ejecutan el trabajo. Son de dos clases: dos servicios que
corren siempre, cada uno en su contenedor, y tres piezas que sólo se usan para
correr lo pesado en ClusterUY.

## Los dos servicios

| Carpeta | Dispara por | Lee | Qué hace |
|---|---|---|---|
| [`collection/`](collection/README.md) | Reloj | La tabla `schedule` | Lanza el recolector de cada red a su hora. |
| [`processing/`](processing/README.md) | Demanda | Las tablas `run` y `evaluation` | Preprocesa, corre los modelos de tópicos y evalúa. |

Uno es un scheduler y el otro un consumidor de cola. Van en contenedores
separados porque una corrida de modelo dura horas y no tiene que arrastrar al
recolector si se cae, y porque sus dependencias son mucho más pesadas.

Ninguno expone puerto ni recibe pedidos. Se coordinan con el resto por la base:
la API escribe y ellos leen en su próximo ciclo.

## Las piezas del cluster

En el cluster no hay base, API ni frontend. Una tarea marcada «Ejecutar en el
cluster» se exporta a archivos, se corre allá y su resultado se importa después.

| Carpeta | Qué hace |
|---|---|
| [`cluster/`](cluster/README.md) | La capa de SLURM: lanza una tarea exportada, encadenando preprocesamiento y modelo si hacen falta los dos. Es el punto de entrada. |
| [`cluster/cluster_preprocessing/`](cluster/cluster_preprocessing/README.md) | El ejecutor de preprocesamiento: de un CSV de mensajes a un CSV con los textos limpios. |
| [`cluster/cluster_modeling/`](cluster/cluster_modeling/README.md) | El ejecutor de modelos: de un CSV de textos limpios a una carpeta de resultado. |

Los dos ejecutores usan las mismas librerías que el orquestador de
procesamiento ([`lib/preprocessing`](../lib/preprocessing/README.md) y [`lib/nlp_processor`](../lib/nlp_processor/README.md)), así que una tarea da
lo mismo corrida acá o en el cluster.
