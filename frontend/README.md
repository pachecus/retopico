# frontend

Dashboard en Streamlit. Solo habla con `api/` por HTTP — nunca con la base.

| | |
| --- | --- |
| Puerto | 8808 |
| A dónde apunta | `API_BASE_URL` (por defecto `http://api:8404`, la red interna de Docker) |

## Páginas

En el orden en que se usan: traer los datos, fijar el corpus, correr sobre él.

### Sección General

| Página | Para qué |
|---|---|
| 🏠 Dashboard | Totales del corpus y salud del sistema. |

### Sección Tópicos

| Página | Para qué |
| --- | --- |
| ⚙️ Tareas | Encolar tareas de preprocesamiento o de modelo y seguir su estado y su log en vivo. Al encolar se eligen las fuentes: redes enteras o foros sueltos. Una tarea se puede marcar para el cluster: se exporta (CSV, textos procesados y YAML) y se importa su resultado desde la misma tarjeta. |
| 🖧 Tópicos | Pendiente. |
| 🔀 Pipelines | Crear, ver, editar Pipelines y modulos de preprocesamiento. |

### Sección Corpus

| Página | Para qué |
| --- | --- |
| 💬 Mensajes | Estadísticas y muestreo aleatorio de mensajes, filtrable por snapshot, idioma(s) y confianza de la detección. Incluye la distribución de esa confianza en tramos. |
| 🌐 Scraping | Qué se scrapea y a qué hora. Pausar, editar, reactivar y ver los logs de cada corrida. |
| 📸 Snapshots | Fijar y listar los cortes reproducibles del corpus. |

Las dos primeras espejan los dos orquestadores: **Scraping** ↔
`orchestrators/scraping`, **Tareas** ↔ `orchestrators/processing`.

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
| `components/sources.py` | Las fuentes de una tarea: el selector de redes y foros de "Encolar tarea" y el resumen en una línea que muestran la cola y Tópicos. |

## Las fuentes de una tarea

En "Encolar tarea" hay una fila por red social. Su casilla incluye o descarta
todos los foros de la red de un clic; el expander de al lado tiene una casilla
por foro, para elegir sueltos. El estado de la red se lee en el símbolo:

| Símbolo | Significa |
| --- | --- |
| `＋` | Entran todos los foros de la red. |
| `−` | Entran algunos (dice cuántos). |
| `✕` | No entra ninguno. |

Es `✕` y no `X` porque hay una red que se llama X. La cola y la ficha "Cómo se
hizo" de Tópicos muestran el mismo resumen en una línea.

Si no se descarta nada, la tarea se guarda sin filtro de fuentes —como las
anteriores a este selector— y corre sobre todo lo que haya. Las redes retiradas
aparecen marcadas y se eligen igual: se dejaron de recolectar, pero sus mensajes
siguen siendo corpus.

Lo elegido se guarda aparte de las casillas (`nueva_tarea_foros_excluidos` en
`session_state`) y cada casilla se pinta desde ahí. No es un rodeo: las
etiquetas cambian con el símbolo, y Streamlit puede tomar una casilla con otra
etiqueta por una nueva y perderle el valor. Por lo mismo el expander lleva una
etiqueta fija; si cambiara, se cerraría con cada clic.

## Lo que se refresca solo

Nada del backend es sincrónico: encolar una corrida devuelve enseguida y el
orquestador la levanta después. Por eso las vistas usan `st.fragment(run_every=…)`,
que reejecuta **sólo ese pedazo** de la página en vez de recargarla entera.

| Panel | Cada |
| --- | --- |
| Cola de tareas | 5 s |
| Log en vivo | 3 s |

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

## Dos cosas que se rompieron una vez y conviene no repetir

**Los `format_func` de un selectbox necesitan default.** El widget recuerda su
valor entre reruns; si ese id ya no está en la lista (un snapshot borrado, una
red social que alguien ocupó mientras tanto), un `next(...)` sin default lanza
`StopIteration` y **se cae la página entera**. Va siempre con un diccionario y
`.get(i, …)`.

**El timeout es por llamada.** El default son 10 segundos, corto a propósito
porque varios paneles refrescan solos y una request colgada dejaría el panel
congelado. Pero crear un snapshot cuenta el corpus entero y tarda unos 15: usa
`TIMEOUT_LARGO`. Sin eso la operación se completaba en la base y la pantalla
mostraba un error.

## Nada de ids en pantalla

Un `id_pp: 1` no le dice nada a un usuario. Los combos se arman por nombre y las
tarjetas muestran el nombre del pipeline, del modelo y del snapshot; los nombres
de archivo de log (`schedule_1_20260824_030000`) se muestran como fecha y hora.
Los ids viajan en los payloads y no se ven.
