# frontend

[← Volver al índice](../README.md#mapa-de-la-documentación)

Dashboard en Streamlit. Solo habla con `api/` por HTTP — nunca con la base.

| | |
| --- | --- |
| Puerto | 8808 |
| A dónde apunta | `API_BASE_URL` (por defecto `http://api:8404`, la red interna de Docker) |

## Páginas

En el orden en que se usan: traer los datos, fijar el corpus, correr sobre él.

### Dashboard

| Página | Para qué |
|---|---|
| 📊 Dashboard | Totales del corpus y salud del sistema. |

### Gestión de Modelos

| Página | Para qué |
| --- | --- |
| ⚙️ Tareas | Encolar tareas de preprocesamiento o de modelo y seguir su estado y su log en vivo. Al encolar se eligen las fuentes: redes enteras o foros sueltos. Una tarea se puede marcar para el cluster: se exporta (CSV, textos procesados y YAML) y se importa su resultado desde la misma tarjeta. |
| 🖧 Tópicos | Explorar una tarea de modelo terminada: la calidad del run y de cada tópico según sus evaluaciones, el flujo de redes y foros a tópicos (Sankey), cómo se hizo el run y una guía de las métricas. Desde acá se encolan y recalculan las evaluaciones, y se exporta o importa la ficha de un run. |
| 🧠 Modelos | Dar de alta los algoritmos y crear, editar y borrar sus instancias, cada una con sus hiperparámetros. |
| 🔢 Grid search | Probar varias combinaciones de hiperparámetros de un modelo de una vez: una instancia y una tarea de entrenamiento por combinación, sobre el mismo corpus, pipeline y fuentes, en tu PC o en el cluster. Ver [El grid search](#el-grid-search). |
| 📝 Prompts | Crear, ver, importar y borrar los prompts del modelo LLM: la estrategia y, por fase, la consigna y de 0 a N ejemplos. Un prompt no se edita: modificarlo es crear otro a partir de él. |
| 🔀 Pipelines | Crear, ver, editar Pipelines y modulos de preprocesamiento. |

### Gestión de Mensajes

| Página | Para qué |
| --- | --- |
| 💬 Mensajes | Estadísticas y muestreo aleatorio de mensajes, filtrable por snapshot, idioma(s) y confianza de la detección. Incluye la distribución de esa confianza en tramos. |
| 🌐 Scraping | Qué se scrapea y a qué hora. Pausar, editar, reactivar y ver los logs de cada corrida. |
| 💾 Snapshots | Fijar y listar los cortes reproducibles del corpus. |

Dos de ellas espejan los dos orquestadores: **Scraping** ↔
[`orchestrators/scraping`](../backend/orchestrators/scraping/README.md), **Tareas** ↔ [`orchestrators/processing`](../backend/orchestrators/processing/README.md).

La navegación automática de Streamlit está oculta por CSS, así que el
único orden que se ve es el del sidebar.

Una aclaración de vocabulario, porque las dos páginas hablan de cosas parecidas:
una **tarea** es una fila de `run` —se encola una vez y se ejecuta una vez—,
mientras que una **corrida** es cada ejecución de un job de scraping, que se
repite todos los días. Cada corrida y cada tarea deja su propio archivo de log.

## Componentes compartidos

| Archivo | Qué es |
| --- | --- |
| `components/api.py` | Las llamadas a la API. Devuelven `(datos, error)` en vez de lanzar: en una página de Streamlit un error de red se muestra en pantalla, no corta el render. |
| `components/ui.py` | Badges de estado, render de logs y formateo de nombres de corrida. |
| `components/sidebar.py` | Navegación. |
| `components/tasks.py` | Abrir «Encolar tarea» con valores ya cargados, desde la cola de Tareas o desde el muestreo de Mensajes. |
| `components/language.py` | El filtro por idioma detectado y confianza, compartido por Mensajes, Tareas y Grid search. |
| `components/sources.py` | Las fuentes de una tarea: el selector de redes y foros de "Encolar tarea" y del grid search, y el resumen en una línea que muestran la cola, Tópicos y el grid search. |
| `components/cluster.py` | La sección «Correr en el cluster» de una tarea, paso a paso. Arma los comandos con `CLUSTER_USUARIO` y `CLUSTER_CARPETA_LOCAL` del `.env`. |
| `components/grilla.py` | Lo que el grid search no dibuja: leer los valores de cada hiperparámetro, combinarlos, nombrar las combinaciones y armar los pasos del cluster para la grilla entera. |
| `components/topic_quality.py` | La calidad de cada tópico de un run, cruzando sus evaluaciones. |
| `components/sankey.py` | Del resultado de `source_flow` a los arreglos del Sankey. |
| `components/metric_guide.py` | Los textos de la guía de métricas de la página de Tópicos. |

## Las fuentes de una tarea

En "Encolar tarea" y en el grid search hay una fila por red social. Su casilla incluye o descarta
todos los foros de la red de un clic; el expander de al lado tiene una casilla
por foro, para elegir sueltos. El estado de la red se lee en el símbolo:

| Símbolo | Significa |
| --- | --- |
| `＋` | Entran todos los foros de la red. |
| `−` | Entran algunos (dice cuántos). |
| `✕` | No entra ninguno. |

La cola, la ficha "Cómo se hizo" de Tópicos y la vista de una grilla muestran
el mismo resumen en una línea.

Si no se descarta nada, la tarea se guarda sin filtro de fuentes —como las
anteriores a este selector— y corre sobre todo lo que haya. Las redes retiradas
aparecen marcadas y se eligen igual: se dejaron de recolectar, pero sus mensajes
siguen siendo corpus.

Lo elegido se guarda aparte de las casillas (`nueva_tarea_foros_excluidos` en
`session_state`, `gr_foros_excluidos` en el grid search) y cada casilla se pinta
desde ahí. No es un rodeo: las
etiquetas cambian con el símbolo, y Streamlit puede tomar una casilla con otra
etiqueta por una nueva y perderle el valor. Por lo mismo el expander lleva una
etiqueta fija; si cambiara, se cerraría con cada clic.

## El grid search

Una grilla son varias instancias de un mismo modelo, una por combinación de
hiperparámetros, cada una con su tarea de entrenamiento, todas sobre el mismo
corpus, pipeline y fuentes. No agrega nada al backend: la página llama a
`POST /model-instances` y `POST /runs` una vez por combinación. Tampoco hay una
tabla de grillas: las tareas de una se reconocen por `params_r["grilla"]`, que
guarda su nombre y que el backend ignora. Por eso el nombre no se puede repetir.

Cada hiperparámetro lleva uno o varios valores separados por coma; con uno solo
queda fijo, y los que tienen varios se combinan entre sí:

| Tipo | Cómo se escribe |
| --- | --- |
| Entero | `10, 20, 30` |
| Decimal | `0.01, 0.1`. El decimal va con punto, y `0,5` se rechaza por ambiguo: podría ser 0.5 o dos valores. |
| Texto | Entre comillas dobles o simples: `"es", 'en'`. Sin comillas, una coma dentro del texto no se distinguiría de la que separa valores. |
| Opciones cerradas y sí/no | Un multiselect con las opciones del schema. |

`null`, sin comillas, es el valor automático en los que lo aceptan. Son 512
combinaciones como máximo (`MAX_COMBINACIONES` en `components/grilla.py`): no es
un límite del cluster sino un freno contra una grilla enorme por error. Cada
combinación es un job, dos correos y un `.zip` para importar, y crear la grilla y
"Preparar archivos" van de a una tarea, así que una grilla de cientos tarda
minutos en esos dos pasos.

Cada instancia y su tarea se llaman como la grilla más los hiperparámetros que
cambian (`bt-oct · num_topics=5 alpha=null`). Si alguno no entra en los 100
caracteres de `name_mi`, las claves se abrevian en todas
(`min_cluster_size` → `mcs`); si ni así entra, la página pide acortar el nombre.
No se recorta, porque dos combinaciones podrían quedar con el mismo nombre.

"🖥️ Ejecutar en el cluster" decide dónde corren:

- **Desmarcado:** las tareas quedan en READY y las toma el orquestador local
  una por una, como cualquier otra.
- **Marcado:** quedan esperando el resultado del cluster, y la vista de la
  grilla da los pasos para correrlas todas juntas. Ver
  [Una grilla entera](../backend/orchestrators/cluster/README.md#una-grilla-entera).
  Para armar el bloque de lanzar, la página lee la instancia de cada tarea: las
  que tienen el mismo `embeddings` van encadenadas, para que calculen los
  embeddings una sola vez.

Los resultados del cluster se importan de dos formas, a elegir en el último
paso: el `grilla_<nombre>.tar` entero, que se lee en memoria sin descomprimirlo
(`grilla.zips_de_tar`), o los `run_<id>_modelo.zip` sueltos, para importar solo
algunos. El TAR de una grilla grande puede pasar los 200 MB que Streamlit acepta 
por defecto: el `Dockerfile` sube el límite a 2 GB. En la PC, el TAR se baja a
`<nombre>\` dentro de `CLUSTER_CARPETA_LOCAL`, una carpeta por grilla; lo
que se baja desde el navegador (el CSV y las configuraciones) sigue yendo a la
carpeta de descargas, porque el navegador no deja elegir otra.

La vista de una grilla muestra el estado de cada tarea y cuántos tópicos sacó.
Ese número sale de la evaluación `topic_diversity`, como en el Dashboard:
`run.topic_qtty_r` no lo escribe nadie. Para comparar en detalle, cada tarea
terminada está en Tópicos. Borrar la grilla borra solo las tareas sin resultado
(INTERRUPTED o ERROR) y sus instancias. Las terminadas se quedan, porque la API
no deja borrar una tarea con tópicos.

## Lo que se refresca solo

Nada del backend es sincrónico: encolar una corrida devuelve enseguida y el
orquestador la levanta después. Por eso las vistas usan `st.fragment(run_every=…)`,
que reejecuta **sólo ese pedazo** de la página en vez de recargarla entera.

| Panel | Cada |
| --- | --- |
| Cola de tareas | 5 s |
| Log en vivo | 3 s |
| Evaluaciones de un run, en Tópicos | 5 s |
| Dashboard | 10 s |

Un detalle que cuesta una tarde si se pasa por alto: **todo lo que el fragment
necesita va adentro del fragment**. Cuando se reejecuta solo, el script de afuera
**no corre**, así que una variable capturada por closure queda desactualizada —
en nuestro caso el `id` de la tarea elegida llegaba en `None` y la llamada salía
como `/runs/None/log`, que devuelve 422.

Meter el `st.selectbox` adentro no pierde la selección: un widget con `key`
conserva su valor entre reruns.

Por lo mismo, la lista de jobs de Scraping **no** se refresca sola: tiene
formularios de edición adentro, y un fragment reejecutándose los pisaría. Ahí el
refresco es manual.
