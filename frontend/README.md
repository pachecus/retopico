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
| 🖧 Tópicos | Explorar una tarea de modelo terminada: la calidad del run y de cada tópico según sus evaluaciones, el flujo de redes y foros a tópicos (Sankey), cómo se hizo el run y una guía de las métricas. Desde acá se encolan y recalculan las evaluaciones, y se exporta o importa la ficha de un run. Su pestaña «📈 Comparar runs» abre esa página con el run elegido. |
| 📈 Comparar runs | Poner lado a lado una o más grillas enteras y runs sueltos, propios o importados, con las métricas que se elijan. Avisa si los runs no son comparables entre sí. Ver [Comparar runs](#comparar-runs). |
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
| `components/comparison.py` | Comparar runs entre sí: lleva los propios y los importados a una misma forma, saca los hiperparámetros que cambian entre ellos, avisa qué los hace no comparables y marca el mejor en cada métrica. |
| `components/comparison_guide.py` | Los textos de «Cómo leer este gráfico» de cada pestaña de Comparar runs que no se lee sola. |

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

`null`, sin comillas, es el valor automático en los que lo aceptan. Son 50
combinaciones como máximo, porque cada una es un job en el cluster y un `.zip`
para importar.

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

La vista de una grilla muestra el estado de cada tarea y cuántos tópicos sacó.
Ese número sale de la evaluación `topic_diversity`, como en el Dashboard:
`run.topic_qtty_r` no lo escribe nadie. Para comparar en detalle, «📈 Comparar
esta grilla» abre [Comparar runs](#comparar-runs) con sus tareas terminadas, y
cada una sigue estando en Tópicos. Borrar la grilla borra solo las tareas sin resultado
(INTERRUPTED o ERROR) y sus instancias. Las terminadas se quedan, porque la API
no deja borrar una tarea con tópicos.

## Comparar runs

Los runs se eligen de dos maneras, y se suman sin repetir: grillas, una o
más, que traen todas sus tareas terminadas, y runs sueltos, propios o
importados (📥). Las grillas son sólo las propias: las de un importado no se
agrupan.

De cada run se usa su ficha (`GET /runs/{id_r}/exportar/ficha`, o la guardada
de un importado). Un run propio sin ninguna evaluación terminada no tiene
ficha: entra igual, sin métricas y con el snapshot y el pipeline sólo por
nombre. Lo que hace cada cálculo está en `components/comparison.py`.

**Las métricas** se marcan agrupadas como en la guía de métricas de Tópicos.
`source_flow` no está: es descriptiva, no tiene un número para comparar. Tampoco
las ubicaciones del mapa (`topic_embedding_*`), que tienen su pestaña. Una
casilla que no se tocó sigue a la selección: queda marcada si algún run
elegido tiene esa evaluación, en cualquier estado, y si ninguno tiene
ninguna, quedan todas. Una vez tocada, manda lo que se eligió.

**Evaluar lo que falta.** Sobre los runs elegidos y las métricas marcadas, dos
botones, cada uno con un popover que lista qué se va a encolar:

- **▶️ Evaluar lo que falta** encola las que no se calcularon o quedaron en
  ERROR o INTERRUPTED.
- **🔁 Recalcular las de versión vieja** aparece con un aviso de versión y
  recalcula con `force` las de los runs propios: el resultado nuevo pisa al
  viejo.

Los importados no entran: sus mensajes no están en esta base. Mientras haya
alguna en cola o corriendo, un panel lo cuenta y, cuando terminan, recarga la
página con los resultados nuevos. Las que terminan en ERROR quedan contadas;
el motivo está en la pestaña Calidad de Tópicos.

**Los avisos** dicen qué hace que los runs no sean del todo comparables, sin
impedir la comparación:

| Aviso | Cuándo |
| --- | --- |
| Snapshot | Corren sobre cortes distintos del corpus, o uno sobre la base entera. |
| Mensajes del snapshot | El snapshot se llama igual pero tiene otra cantidad de mensajes: pasa con un importado. |
| Filtros del corpus | Otras fechas, idiomas o confianza. Son las claves de `params_r` que lee `crud.mensajes_para_run`; `grilla` y `cluster` no cuentan. |
| Fuentes | Otras redes o foros. Se comparan por nombre: los `id_f` de un importado son los de otra base. |
| Pipeline / Pasos del pipeline | Otro preprocesamiento, o uno con el mismo nombre y otros pasos. |
| Versión / Parámetros de un método | El resultado se calculó con otro criterio o con otros parámetros. Los propios se recalculan; los importados, su autor. |
| Métricas con pesos entre modelos | `topic_similarity` y `coherence_npmi_weighted` usan los pesos de las palabras, que cada modelo calcula a su manera. |
| Entrenamiento o inferencia | Sólo informa. |

**La tabla** tiene una fila por run. Con un solo modelo, cada hiperparámetro
que cambia entre los runs es una columna y los que valen igual en todos van
aparte. Con varios modelos las claves no se comparten, así que una sola
columna muestra, en cada fila, los que cambian entre los runs de su mismo
modelo. La configuración de ejecución que no cambia el resultado (`hilos`,
`dispositivo`, `precision`, `derivar_hilos`, `trust_remote_code`) no aparece;
`unidad` y `embeddings` sí. Un hiperparámetro que la instancia no escribió se
compara con su default del schema del modelo.

El mejor valor de cada métrica va en verde, según si es mejor más alto o más
bajo. Una celda **None** es una métrica sin evaluar: Streamlit no deja
mostrar otra cosa sin pasar los números a texto, y la tabla se ordena por
ellos. **—** es un hiperparámetro que el run no tiene.

El CSV trae la tabla con todos los hiperparámetros, no sólo los que cambian,
y el corpus de cada run.

**Los gráficos** van en pestañas al lado de la tabla, con las métricas
marcadas. Los nombres son cortos para que las nueve entren en una fila. Debajo de
cada gráfico que no se lee solo (todos menos las barras por métrica y «Cómo se
hizo») hay un expander «Cómo leer este gráfico»: qué buscar y qué no concluir.

Debajo de la tabla, en la misma pestaña, van las **coordenadas paralelas**: un eje
por métrica, con lo mejor arriba (los de «menos es mejor», marcados con ↓, dados
vuelta), y una línea por run, cada uno con su color. Con un solo modelo, antes van
los hiperparámetros numéricos que cambian. Un multiselect elige qué runs se ven; el
color de cada run y la escala de los ejes no cambian al sacar otros. Se filtra
arrastrando sobre un eje. Un run sin todas las métricas marcadas no entra: la línea
se cortaría.

| Pestaña | Qué muestra |
| --- | --- |
| 📊 Métricas | Un panel por métrica, cada uno con su eje, y una barra por run. La mejor lleva borde; la línea punteada es el azar (NPMI 0, lift 1). |
| 📈 Hiperparámetros | Cada métrica contra un hiperparámetro que cambia («Hiperparámetro en el eje x»). Con «Separar en líneas por», otro hiperparámetro da una línea por cada valor que toma. Con varios modelos se elige uno: sus claves no se comparten. La línea une el promedio de los runs con el mismo valor. |
| ⚖️ Pares | Una métrica contra otra, con atajos para los pares que la guía pide leer juntos. Los runs que ningún otro supera en las dos (el frente de Pareto, de `comparison.pareto_front`) llevan etiqueta y una línea blanca que los une; el azar de cada eje va en celeste (x) y amarillo (y). |
| 🩺 Tópicos | Lo que dice cada tópico, con las mismas filas y alertas que la tabla de tópicos de Tópicos (`topic_quality.topic_rows`): un box plot por run para cada métrica con valor por tópico (el lift, en escala logarítmica); un mapa de calor con qué parte de los tópicos de cada run tiene cada alerta, vacío si al run le falta la evaluación que la alerta necesita; y la porción de mensajes de cada tópico, de mayor a menor. El grupo sin tópico no entra. |
| 🧾 Cómo se hizo | Una columna por run y una fila por aspecto: el run, el corpus, cada hiperparámetro y cada evaluación. Resalta las filas que difieren; un hiperparámetro se compara sólo entre los runs que lo tienen, para que mezclar modelos no resalte todo. «Solo lo que cambia» esconde el resto. |
| 🏅 Posiciones | En qué puesto queda cada run en cada métrica (`comparison.ranks`): el 1.º es el mejor, sea de «más» o de «menos es mejor», y los empates comparten puesto. Las filas van por puesto medio. |
| 🔗 Parejas | Cómo se corresponden los tópicos de dos runs (`comparison.topic_matching`): un mapa de calor de A contra B y la pareja de cada tópico de A. La similitud es el coseno de los pesos de sus top 10 palabras o, si los dos runs la tienen, de sus ubicaciones del mapa, centradas en el promedio de los tópicos de los dos (sin centrar, dos tópicos cualquiera dan 0.7). Un tópico tiene pareja desde 0.5, el umbral de la alerta «Parecido a otro», y es mutua si además es el más parecido del otro lado: contar un solo lado engaña cuando varios tópicos de A son casi iguales. |
| 🗺️ Mapa | Los tópicos de todos los runs elegidos en un mismo espacio, en 3D o 2D, con el modelo de embeddings que se elija (`topic_embedding_*`, ver «Ubicación de los tópicos» en el README de `lib/evaluation`). La proyección es PCA de los vectores de todos juntos, así que si cambia la selección cambia el mapa; dice cuánta varianza explican los ejes. El botón «Calcular el mapa» encola la variante para los runs que no la tienen. |

Cada modelo tiene siempre el mismo color (`MODEL_ORDER`), elija quien elija qué
runs, salvo donde lo que importa es separar los runs: en las coordenadas
paralelas, en el tamaño de los tópicos y en el Mapa el color es el del run (en
el Mapa, el símbolo es el del modelo). La paleta no es la de `sankey.PALETTE`: esa no pasa el chequeo de
daltonismo (su verde y su naranja se confunden), y la de acá sí, entre colores
vecinos. En un scatter todos los colores quedan juntos y ninguna paleta de siete
alcanza, así que ahí el modelo lleva además su símbolo, y un importado, el
símbolo vacío. Los gráficos usan su plantilla oscura (`theme=None`) y no el tema
de Streamlit, que les pondría un fondo claro contra el que la paleta no se
validó.

## Lo que se refresca solo

Nada del backend es sincrónico: encolar una corrida devuelve enseguida y el
orquestador la levanta después. Por eso las vistas usan `st.fragment(run_every=…)`,
que reejecuta **sólo ese pedazo** de la página en vez de recargarla entera.

| Panel | Cada |
| --- | --- |
| Cola de tareas | 5 s |
| Log en vivo | 3 s |
| Evaluaciones de un run, en Tópicos | 5 s |
| Evaluaciones en cola, en Comparar runs (sólo mientras haya alguna) | 5 s |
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
