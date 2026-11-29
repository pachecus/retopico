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
| | Dashboard | Qué está pasando ahora (la tarea que corre, la cola, la recolección), qué requiere atención, y cómo van los modelos. |
| Tareas | Tareas | Encolar tareas de preprocesamiento o de modelo y seguir su estado y su log en vivo. Al encolar se eligen las fuentes: redes enteras o foros sueltos. Una tarea se puede marcar para el cluster: se exporta (CSV, textos procesados y YAML) y se importa su resultado desde la misma tarjeta. |
| Tareas | Grid search | Probar varias combinaciones de hiperparámetros de un modelo de una vez: una instancia y una tarea de entrenamiento por combinación, sobre el mismo corpus, pipeline y fuentes, en tu PC o en el cluster. Ver [El grid search](#el-grid-search). |
| Evaluación | Tópicos | Explorar una tarea de modelo terminada: la calidad del run y de cada tópico según sus evaluaciones, el flujo de redes y foros a tópicos (Sankey), un mapa con todos los tópicos como burbujas unidas por palabras o hilos en común y los mensajes crudos de cada uno, quién lideró, cuánto pesó cada tópico en el tiempo y cuántos mensajes tuvo cada uno (por día, semana o mes), los mensajes de un tópico entre dos fechas (con un clic en una celda del mapa de calor o eligiéndolos), cómo se hizo el run y una guía de las métricas. Desde acá se encolan y recalculan las evaluaciones, y se exporta o importa la ficha de un run. Su pestaña «Comparar runs» abre esa página con el run elegido. |
| Evaluación | Comparar runs | Poner lado a lado una o más grillas enteras y runs sueltos, propios o importados, con las métricas que se elijan. Avisa si los runs no son comparables entre sí. Ver [Comparar runs](#comparar-runs). |
| Evaluación | Evolución | Cómo cambian los temas de una ventana de tiempo a la siguiente. **Nueva serie**: un mismo modelo sobre ventanas de N días que se superponen M días (por defecto 6 y 3), con vista previa de los mensajes de cada ventana; crea una instancia y una tarea por ventana, locales o para el cluster, y se puede probar primero con la primera. **Series**: el avance de cada una y el resto de sus ventanas. **Analizar**: empareja los tópicos de las ventanas (por palabras, y por mensajes donde se superponen) y los muestra por corriente (tópicos seguidos a lo largo de las ventanas, armadas con todo lo conectado o solo con los mejores pares mutuos, con una tabla que compara las dos formas), como tendencias (ridgeline y ranking de las corrientes por ventana), por foro y red, como flujo, como eventos (nacimientos y muertes, un mapa de calor por tipo y ventana, y el detalle de cada división o fusión) y por ventana, junto con la misma serie sin superposición para ver cuánto de la continuidad pone la superposición. El cálculo lo hace la API (`/evolucion/*`, ver `backend/lib/topic_evolution`). |
| Modelo | Modelos | Dar de alta los algoritmos y crear, editar y borrar sus instancias, cada una con sus hiperparámetros. |
| Modelo | Pipelines | Crear, ver y editar pipelines y módulos de preprocesamiento, con el diagrama de cada pipeline y un sandbox para comparar un mensaje antes y después. |
| Modelo | Prompts | Crear, ver, importar y borrar los prompts del modelo LLM: la estrategia y, por fase, la consigna y de 0 a N ejemplos. Un prompt no se edita: modificarlo es crear otro a partir de él. |
| Mensajes | Mensajes | Estadísticas y muestreo aleatorio de mensajes, filtrable por snapshot, idioma(s) y confianza de la detección. Incluye la distribución de esa confianza en tramos. |
| Mensajes | Recolección | Qué se recolecta y a qué hora. Pausar, editar, reactivar y ver los logs de cada corrida; la ventana del corpus, las redes y los foros. |
| Mensajes | Snapshots | Fijar y listar los cortes reproducibles del corpus, con la curva de cómo creció. |

Dos de ellas espejan los dos orquestadores: **Recolección** ↔
[`orchestrators/collection`](../backend/orchestrators/collection/README.md), **Tareas** ↔ [`orchestrators/processing`](../backend/orchestrators/processing/README.md).

La navegación automática de Streamlit está apagada en `.streamlit/config.toml`
(`client.showSidebarNavigation`): el único orden que se ve es el del sidebar,
que sale de la lista `NAV` de `components/sidebar.py`. Los accesos rápidos del
Dashboard y de la portada usan la misma lista.

Una aclaración de vocabulario, porque las dos páginas hablan de cosas parecidas:
una **tarea** es una fila de `run` —se encola una vez y se ejecuta una vez—,
mientras que una **corrida** es cada ejecución de un job de recolección, que se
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
| `components/api.py` | Las llamadas a la API, el único cliente. Devuelven `(datos, error)` en vez de lanzar: en una página de Streamlit un error de red se muestra en pantalla, no corta el render. `fetch` es el de casi todas las páginas; `leer` y `pedir`, los que tenían Mensajes y Pipelines, con sus tiempos de espera y sus mensajes. |
| `components/estados.py` | Los estados de tareas, evaluaciones y jobs (`READY`, `FINISHED`…), copia de `backend/lib/dominio/estados.py`. Un test del backend compara las dos. |
| `components/ui.py` | Lo visual compartido: badges de estado, tarjetas con número (`metric_card`, `metric_row`), fichas de parámetros (`param_chips`), el diagrama de flujo (`flujo`), las cantidades con punto de miles (`numero`), el render de logs, y los colores y las animaciones de toda la app (`MOVIMIENTO_CSS`). |
| `components/colores.py` | Los colores con significado: el de cada red social y la paleta de los gráficos de cada tema. |
| `components/sidebar.py` | Navegación (`NAV`), el logo según el tema y el CSS común de todas las páginas. |
| `components/tareas.py` | Abrir «Encolar tarea» con valores ya cargados, desde la cola de Tareas o desde el muestreo de Mensajes. |
| `components/idioma.py` | El filtro por idioma detectado y confianza, compartido por Mensajes, Tareas y Grid search. |
| `components/fuentes.py` | Las fuentes de una tarea: el selector de redes y foros de "Encolar tarea" y del grid search, y el resumen en una línea que muestran la cola, Tópicos y el grid search. |
| `components/cluster.py` | La sección «Correr en el cluster» de una tarea, paso a paso. Arma los comandos con `CLUSTER_USUARIO` y `CLUSTER_CARPETA_LOCAL` del `.env`. |
| `components/grilla.py` | Lo que el grid search no dibuja: leer los valores de cada hiperparámetro, combinarlos, nombrar las combinaciones y armar los pasos del cluster para la grilla entera. |
| `components/calidad_topicos.py` | La calidad de cada tópico de un run, cruzando sus evaluaciones. |
| `components/sankey.py` | Del resultado de `source_flow` a los arreglos del Sankey. |
| `components/mapa_topicos.py` | El mapa de tópicos de Tópicos: las tres medidas de las líneas, la disposición de las burbujas (numpy, sin networkx) y la figura. |
| `components/tendencias.py` | Ridgeline, mapa de calor (con celdas que se eligen con un clic) y ranking (bump chart, con temas resaltables desde un selector o con un clic) de temas en el tiempo: los tópicos de un run por día, semana o mes en Tópicos y las corrientes por ventana en Evolución. |
| `components/guia_metricas.py` | Los textos de la guía de métricas de la página de Tópicos. |
| `components/comparar.py` | Comparar runs entre sí: lleva los propios y los importados a una misma forma, saca los hiperparámetros que cambian entre ellos, avisa qué los hace no comparables y marca el mejor en cada métrica. |
| `components/guia_comparar.py` | Los textos de «Cómo leer este gráfico» de cada pestaña de Comparar runs que no se lee sola. |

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
`run.topic_qtty_r` no lo escribe nadie. Para comparar en detalle, «Comparar
esta grilla» abre [Comparar runs](#comparar-runs) con sus tareas terminadas, y
cada una sigue estando en Tópicos. Borrar la grilla borra solo las tareas sin resultado
(INTERRUPTED o ERROR) y sus instancias. Las terminadas se quedan, porque la API
no deja borrar una tarea con tópicos.

## Comparar runs

Los runs se eligen de dos maneras, y se suman sin repetir: grillas, una o
más, que traen todas sus tareas terminadas, y runs sueltos, propios o
importados. Las grillas son sólo las propias: las de un importado no se
agrupan.

De cada run se usa su ficha (`GET /runs/{id_r}/exportar/ficha`, o la guardada
de un importado). Un run propio sin ninguna evaluación terminada no tiene
ficha: entra igual, sin métricas y con el snapshot y el pipeline sólo por
nombre. Lo que hace cada cálculo está en `components/comparar.py`.

**Las métricas** se marcan agrupadas como en la guía de métricas de Tópicos.
`source_flow` no está: es descriptiva, no tiene un número para comparar. Tampoco
las ubicaciones del mapa (`topic_embedding_*`), que tienen su pestaña. Una
casilla que no se tocó sigue a la selección: queda marcada si algún run
elegido tiene esa evaluación, en cualquier estado, y si ninguno tiene
ninguna, quedan todas. Una vez tocada, manda lo que se eligió.

**Evaluar lo que falta.** Sobre los runs elegidos y las métricas marcadas, dos
botones, cada uno con un popover que lista qué se va a encolar:

- **Evaluar lo que falta** encola las que no se calcularon o quedaron en
  ERROR o INTERRUPTED.
- **Recalcular las de versión vieja** aparece con un aviso de versión y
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

La asignación se compara con la **concentración ajustada**
(`global.lift_normalized`, ver `comparar.GLOBAL_FIELD`), no con la concentración
sin ajustar, que crece cuanto más
chicos son los tópicos. Un resultado anterior a la versión 3 no lo trae: queda
en None y el aviso de versión ofrece recalcularlo. Al lado van **Uso con
outliers** y **Outliers**, con todos los mensajes con texto del run como total. Se
calculan con lo que ya guarda el resultado (`comparar.assignment_use`) y no
compiten por el mejor valor: sirven para ver si un run mejora sus números
mandando mensajes a outliers.

El CSV trae la tabla con todos los hiperparámetros, no sólo los que cambian,
el corpus de cada run y, con la asignación marcada, la concentración sin ajustar (columna `lift_crudo`).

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
| Métricas | Un panel por métrica, cada uno con su eje, y una barra por run. La mejor lleva borde; la línea punteada es el azar (NPMI 0, concentración ajustada 0). |
| Hiperparámetros | Cada métrica contra un hiperparámetro que cambia («Hiperparámetro en el eje x»). Con «Separar en líneas por», otro hiperparámetro da una línea por cada valor que toma. Con varios modelos se elige uno: sus claves no se comparten. La línea une el promedio de los runs con el mismo valor. |
| Pares | Una métrica contra otra, con atajos para los pares que la guía pide leer juntos. Los runs que ningún otro supera en las dos (el frente de Pareto, de `comparar.pareto_front`) llevan etiqueta y una línea del color del texto que los une; el azar de cada eje va en celeste (x) y naranja (y). |
| Tópicos | Lo que dice cada tópico, con las mismas filas y alertas que la tabla de tópicos de Tópicos (`calidad_topicos.topic_rows`): un box plot por run para cada métrica con valor por tópico; un mapa de calor con qué parte de los tópicos de cada run tiene cada alerta, vacío si al run le falta la evaluación que la alerta necesita; y la porción de mensajes de cada tópico, de mayor a menor. El grupo sin tópico no entra. |
| Cómo se hizo | Una columna por run y una fila por aspecto: el run, el corpus, cada hiperparámetro y cada evaluación. Resalta las filas que difieren; un hiperparámetro se compara sólo entre los runs que lo tienen, para que mezclar modelos no resalte todo. «Solo lo que cambia» esconde el resto. |
| Posiciones | En qué puesto queda cada run en cada métrica (`comparar.ranks`): el 1.º es el mejor, sea de «más» o de «menos es mejor», y los empates comparten puesto. Las filas van por puesto medio. |
| Parejas | Cómo se corresponden los tópicos de dos runs (`comparar.topic_matching`): un mapa de calor de A contra B y la pareja de cada tópico de A. La similitud es el coseno de los pesos de sus top 10 palabras, con las frases separadas como en `lib/evaluation`, o, si los dos runs la tienen, de sus ubicaciones del mapa, centradas en el promedio de los tópicos de los dos (sin centrar, dos tópicos cualquiera dan 0.7). Un tópico tiene pareja desde 0.5, el umbral de la alerta «Parecido a otro», y es mutua si además es el más parecido del otro lado: contar un solo lado engaña cuando varios tópicos de A son casi iguales. |
| Mapa | Los tópicos de todos los runs elegidos en un mismo espacio, en 3D o 2D, con el modelo de embeddings que se elija (`topic_embedding_*`, ver «Ubicación de los tópicos» en el README de `lib/evaluation`). La proyección es PCA de los vectores de todos juntos, así que si cambia la selección cambia el mapa; dice cuánta varianza explican los ejes. El botón «Calcular el mapa» encola la variante para los runs que no la tienen. |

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

Por lo mismo, la lista de jobs de Recolección **no** se refresca sola: tiene
formularios de edición adentro, y un fragment reejecutándose los pisaría. Ahí el
refresco es manual.
