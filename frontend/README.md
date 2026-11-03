# frontend

[← Volver al índice](../README.md#mapa-de-la-documentación)

ReTópico, la interfaz en Streamlit. Solo habla con `api/` por HTTP — nunca con la base.

| | |
| --- | --- |
| Puerto | 8808 |
| Streamlit | 1.66 (`requirements.txt`). Al cambiar la versión, hay que reconstruir la imagen: `docker compose up -d --build frontend`. |
| A dónde apunta | `API_BASE_URL` (por defecto `http://api:8404`, la red interna de Docker) |

## Páginas

La entrada (`app.py`) es la portada; el resto está en `pages/`. El sidebar las
agrupa en el orden del trabajo: lanzar corridas, ver qué salió, configurar con
qué se corre, y los datos.

| Grupo | Página | Para qué |
| --- | --- | --- |
| | Inicio | La portada: qué es ReTópico, cuatro números del corpus, los tópicos de la última corrida evaluada (con `source_flow`) como una constelación, y por dónde empezar. |
| | Dashboard | Qué está pasando ahora (la tarea que corre, la cola, el scraping), qué requiere atención, y cómo van los modelos. |
| Tareas | Tareas | Encolar tareas de preprocesamiento o de modelo y seguir su estado y su log en vivo. Al encolar se eligen las fuentes: redes enteras o foros sueltos. Una tarea se puede marcar para el cluster: se exporta (CSV, textos procesados y YAML) y se importa su resultado desde la misma tarjeta. |
| Tareas | Grid search | Probar varias combinaciones de hiperparámetros de un modelo de una vez: una instancia y una tarea de entrenamiento por combinación, sobre el mismo corpus, pipeline y fuentes, en tu PC o en el cluster. Ver [El grid search](#el-grid-search). |
| Evaluación | Tópicos | Explorar una tarea de modelo terminada: la calidad del run y de cada tópico según sus evaluaciones, el flujo de redes y foros a tópicos (Sankey), cómo se hizo el run y una guía de las métricas. Desde acá se encolan y recalculan las evaluaciones, y se exporta o importa la ficha de un run. |
| Evaluación | Evolución | Cómo cambian los temas de una ventana de tiempo a la siguiente. **Nueva serie**: un mismo modelo sobre ventanas de N días que se superponen M días (por defecto 6 y 3), con vista previa de los mensajes de cada ventana; crea una instancia y una tarea por ventana, locales o para el cluster, y se puede probar primero con la primera. **Series**: el avance de cada una y el resto de sus ventanas. **Analizar**: empareja los tópicos de las ventanas (por palabras, y por mensajes donde se superponen) y los muestra por corriente (tópicos seguidos a lo largo de las ventanas, armadas con todo lo conectado o solo con los mejores pares mutuos, con una tabla que compara las dos formas), como tendencias (ridgeline y ranking de las corrientes por ventana), por foro y red, como flujo, como eventos (nacimientos y muertes, un mapa de calor por tipo y ventana, y el detalle de cada división o fusión) y por ventana, junto con la misma serie sin superposición para ver cuánto de la continuidad pone la superposición. El cálculo lo hace la API (`/evolucion/*`, ver `backend/lib/topic_evolution`). |
| Modelo | Modelos | Dar de alta los algoritmos y crear, editar y borrar sus instancias, cada una con sus hiperparámetros. |
| Modelo | Pipelines | Crear, ver y editar pipelines y módulos de preprocesamiento, con el diagrama de cada pipeline y un sandbox para comparar un mensaje antes y después. |
| Modelo | Prompts | Crear, ver, importar y borrar los prompts del modelo LLM: la estrategia y, por fase, la consigna y de 0 a N ejemplos. Un prompt no se edita: modificarlo es crear otro a partir de él. |
| Mensajes | Mensajes | Estadísticas y muestreo aleatorio de mensajes, filtrable por snapshot, idioma(s) y confianza de la detección. Incluye la distribución de esa confianza en tramos. |
| Mensajes | Scraping | Qué se scrapea y a qué hora. Pausar, editar, reactivar y ver los logs de cada corrida; la ventana del corpus, las redes y los foros. |
| Mensajes | Snapshots | Fijar y listar los cortes reproducibles del corpus, con la curva de cómo creció. |

Dos de ellas espejan los dos orquestadores: **Scraping** ↔
[`orchestrators/scraping`](../backend/orchestrators/scraping/README.md), **Tareas** ↔ [`orchestrators/processing`](../backend/orchestrators/processing/README.md).

La navegación automática de Streamlit está apagada en `.streamlit/config.toml`
(`client.showSidebarNavigation`): el único orden que se ve es el del sidebar,
que sale de la lista `NAV` de `components/sidebar.py`. Los accesos rápidos del
Dashboard y de la portada usan la misma lista.

Una aclaración de vocabulario, porque las dos páginas hablan de cosas parecidas:
una **tarea** es una fila de `run` —se encola una vez y se ejecuta una vez—,
mientras que una **corrida** es cada ejecución de un job de scraping, que se
repite todos los días. Cada corrida y cada tarea deja su propio archivo de log.

## La visual

El tema se llama **Grafito celeste**, en oscuro y en claro: grafito cálido (o
papel, en el claro), ámbar para las acciones y celeste para los datos; títulos
en Fraunces y el resto en IBM Plex. El logo está en `static/`, en versión
oscura y clara. Con la barra lateral cerrada se ve "RT" con los puntos, y al
abrirla o cerrarla el logo se transforma (`retopico_transicion.svg`): lo dispara
un script chico de `components/sidebar.py`, sólo en ese momento.

**El tema** está en `.streamlit/config.toml`: lo común en `[theme]` y los
colores de cada uno en `[theme.dark]` y `[theme.light]`. Por defecto se usa el
del sistema; se cambia desde el menú de arriba a la derecha (System / Light /
Dark).

**Cada color dice algo**, y en toda la app dice lo mismo:

| Color | Significa |
| --- | --- |
| Celeste | Datos: el corpus, los mensajes, los snapshots. |
| Ámbar | Acciones y preprocesamiento: los botones principales, los pipelines, lo que está en curso. |
| Violeta | El modelo: instancias, hiperparámetros, prompts, lo que espera al cluster. |
| Verde / rojo | Terminado / con error. |
| Gris | Lo secundario: fechas, ids, lo que no domina. |

Cada red social tiene además su color fijo, el mismo en el Sankey, en la
portada y en Mensajes (`color_red` en `components/colores.py`).

**Los colores no se pisan con CSS.** Lo que dibuja Streamlit los toma del tema
(`:blue[…]`, `:orange-badge[…]`, `type="primary"`). Lo que no (Plotly, los SVG,
las animaciones, el log) usa `components/colores.py` en Python y las variables
`--rt-*` en CSS, definidas con `light-dark()` en `MOVIMIENTO_CSS`
(`components/ui.py`), que cambian solas con el tema.

**El movimiento** también vive en `MOVIMIENTO_CSS`, que el sidebar emite en
todas las páginas, y cuelga de las `key=` propias de cada elemento
(`.st-key-*`), no de clases internas de Streamlit. Para sumar una animación:
darle al elemento una key con un prefijo (`tarjeta_…`, `estado_…`), escribir
la regla para ese prefijo y agregarlo al bloque de "reducir movimiento", donde
todo queda quieto. Una key que lleva un valor (`tarjeta_cola_0_v3`) hace que
el elemento vuelva a entrar cuando el valor cambia.

Dos detalles de la 1.66 que no son errores:

- Al cambiar el tema desde el menú, Python se entera en la corrida siguiente:
  la paleta de los gráficos se acomoda al primer clic. El logo cambia al
  instante en Chrome y Edge; en otros navegadores, también al primer clic.
- El menú de Streamlit está en inglés y no se puede traducir.

## Componentes compartidos

| Archivo | Qué es |
| --- | --- |
| `components/api.py` | Las llamadas a la API. Devuelven `(datos, error)` en vez de lanzar: en una página de Streamlit un error de red se muestra en pantalla, no corta el render. |
| `components/ui.py` | Lo visual compartido: badges de estado, tarjetas con número (`metric_card`, `metric_row`), fichas de parámetros (`param_chips`), el diagrama de flujo (`flujo`), las cantidades con punto de miles (`numero`), el render de logs, y los colores y las animaciones de toda la app (`MOVIMIENTO_CSS`). |
| `components/colores.py` | Los colores con significado: el de cada red social y la paleta de los gráficos de cada tema. |
| `components/sidebar.py` | Navegación (`NAV`), el logo según el tema y el CSS común de todas las páginas. |
| `components/tasks.py` | Abrir «Encolar tarea» con valores ya cargados, desde la cola de Tareas o desde el muestreo de Mensajes. |
| `components/language.py` | El filtro por idioma detectado y confianza, compartido por Mensajes, Tareas y Grid search. |
| `components/sources.py` | Las fuentes de una tarea: el selector de redes y foros de "Encolar tarea" y del grid search, y el resumen en una línea que muestran la cola, Tópicos y el grid search. |
| `components/cluster.py` | La sección «Correr en el cluster» de una tarea, paso a paso. Arma los comandos con `CLUSTER_USUARIO` y `CLUSTER_CARPETA_LOCAL` del `.env`. |
| `components/grilla.py` | Lo que el grid search no dibuja: leer los valores de cada hiperparámetro, combinarlos, nombrar las combinaciones y armar los pasos del cluster para la grilla entera. |
| `components/topic_quality.py` | La calidad de cada tópico de un run, cruzando sus evaluaciones. |
| `components/sankey.py` | Del resultado de `source_flow` a los arreglos del Sankey. |
| `components/tendencias.py` | Ridgeline, mapa de calor y ranking (bump chart, con temas resaltables desde un selector o con un clic) de temas en el tiempo: las corrientes por ventana en Evolución. |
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

El interruptor "Ejecutar en el cluster" decide dónde corren:

- **Apagado:** las tareas quedan en READY y las toma el orquestador local
  una por una, como cualquier otra.
- **Prendido:** quedan esperando el resultado del cluster, y la vista de la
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
