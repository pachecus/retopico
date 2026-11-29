# topic_evolution

Sigue cómo nacen, cambian,
se fusionan y desaparecen los temas de una ventana de tiempo a la siguiente,
vinculando los tópicos de runs sobre ventanas consecutivas, que pueden superponerse.

Hoy cada run produce su lista de tópicos y nada la conecta con la de otro run: la
tabla `dynamic_topics` guarda un tópico *por run*, no un tema que dure en el
tiempo. Esta librería arma esa conexión **sin importar el modelo** que produjo los
tópicos (BTM, BERTopic o el modelo LLM), a partir de lo que ya está en la base.

La librería no escribe en la base: sólo lee runs ya corridos. Las series se crean
desde la API y el frontend (abajo).

## Conceptos

| Término | Qué es |
|---|---|
| Ventana | Un run sobre un período de `largo` días. Las ventanas pueden superponerse: con 6 días y 3 de superposición, cada una empieza 3 días después que la anterior y cada día cae en dos. |
| Serie | Varias ventanas en orden cronológico, **con la misma instancia de modelo** (mismos parámetros): si cambia el modelo de una semana a otra, cambia también la granularidad de los tópicos y la comparación pierde sentido. |
| Vínculo | «El tópico `a` de la ventana `t` es el tópico `b` de la ventana `t+1`», con su puntaje. No es uno a uno: así aparecen divisiones y fusiones. |
| Evento | **nace** (sin predecesor), **muere** (sin sucesor), **continúa**, **se divide** (≥ 2 sucesores), **se fusiona** (≥ 2 predecesores), según los vínculos del modo elegido. |
| Corriente | Tópicos seguidos a lo largo de las ventanas a partir de los vínculos, armados de una de las dos formas de abajo. Tolera que un tema falte hasta `--salto` ventanas y vuelva. No es un hilo de un foro. |
| Sin tópico | El grupo de mensajes que el modelo no pudo ubicar (el -1 de BERTopic). No se vincula, pero su tamaño por ventana se reporta. |
| Sin contenido | Un tópico que es casi puro stopword. Tampoco se vincula, y se reporta. |

## Cómo se mide el parecido

- **`palabras`** (la principal): coseno entre las palabras clave de dos tópicos, con
  los pesos normalizados a suma 1 (así un P(w|z) de BTM y un c-TF-IDF de BERTopic
  son comparables). A cada tópico se le **resta el promedio de los de su propia
  ventana**: sin eso, en un modelo que no sacó las stopwords todos los tópicos son
  «de, que, la, el…» y se parecen entre sí. Anda entre períodos y entre modelos
  distintos, y no necesita los mensajes.
- **`mensajes`**: `|A ∩ B| / sqrt(|A|·|B|)` sobre los ids de mensaje, contando en `|A|` y
  `|B|` sólo los mensajes que están en **las dos ventanas**. Es exacta, pero sólo cuando
  hay mensajes en común: dos runs sobre el mismo período, o ventanas que se superponen.
  Entre ventanas contiguas no hay ninguno. Sin el recorte, el mismo tema en dos ventanas
  superpuestas a medias daría a lo sumo 0,5.
- **`centroide`**: coseno entre los promedios de los embeddings de los mensajes de
  cada tópico. No depende de qué palabras eligió cada modelo; necesita los
  embeddings (hoy quedan en `modelos/embeddings/run_<id>` sólo para BERTopic local).
  Está implementada (`lectura.con_centroides`) pero todavía no conectada al comando.
- **`combinado`**: promedia las que tengan señal. Con ventanas superpuestas, palabras y
  mensajes; entre ventanas que no se pisan (por ejemplo al saltear una), sólo palabras.

## Dos formas de armar corrientes

Salen de los mismos vínculos. Las corrientes, los eventos y el flujo usan los del modo
elegido, y `comparar_modos` da los números de las dos sin volver a analizar.

- **`conectadas`** (por defecto): todo lo unido por vínculos, directamente o a través de
  otros, es la misma corriente. Puede abrirse, juntarse y tener varios tópicos en una
  ventana, pero dos tópicos conectados a través de otros pueden no parecerse en nada. Es la
  única forma en la que hay divisiones y fusiones.
- **`mutuas`**: solo los vínculos en los que cada tópico es el más parecido del otro. Da
  cadenas de un tópico por ventana. Mezcla menos, pero reparte un tema en más corrientes y
  a lo largo de varias ventanas puede ir derivando. Un tópico cuyo vínculo no es mutuo queda
  como que nace o muere, así que estas tasas son más altas.

## Vínculos que saltean una ventana

Un tópico sin vínculo hacia adelante se busca hasta `--salto` ventanas más adelante, entre
los que quedaron sin vínculo hacia atrás. No se vincula si, por palabras, los dos tenían un
par en una misma ventana del medio: ahí el tema no faltó. Si uno solo lo tenía, sí se
vincula, porque el otro pudo no estar. `resumen.saltos_descartados` cuenta los pares que no
se vincularon por esto.

## Ventanas superpuestas

`ventanas.generar_ventanas(inicio, fin, largo, superposicion)` arma las ventanas de una
serie: de `largo` días, cada una empieza `largo - superposicion` días después que la
anterior, y una última que no llega a completarse se descarta. La superposición da
continuidad (un tema que cruza el borde de una ventana queda entero en otra) y permite
usar los mensajes, pero tiene dos efectos que la librería corrige o mide:

- **Los volúmenes se inflarían.** Un mensaje está en dos ventanas. El volumen de una corriente
  (`unicos`) y la proporción de mensajes en corrientes persistentes cuentan cada mensaje una
  sola vez. El volumen *por ventana* sigue siendo el de esa ventana.
- **La continuidad también.** Dos ventanas que comparten la mitad de los mensajes se
  parecen en parte por eso. `comparar_sin_superposicion` repite el análisis sobre la
  misma serie tomando una ventana cada `m`, con el menor `m` con el que ya no se pisan
  (con 6/3, las ventanas 0, 2, 4… por un lado y las 1, 3, 5… por otro), y devuelve los
  números comparables lado a lado: duración de las corrientes **en días**, tasas de nacimiento
  y de muerte (sobre los temas que podían nacer o morir) y proporción en corrientes
  persistentes. No hace falta entrenar nada más. El salto permitido se pasa a días: con
  6/3, faltar una ventana son 3 días, menos que una ventana de la subserie, y ahí el salto
  es 0.

En cada par de ventanas superpuestas (30 mensajes en común o más) se mide además el
**acuerdo de las palabras con los mensajes**, el mismo control de abajo: sirve para ver,
con los datos de la propia serie, si el umbral de las palabras es razonable.

La geometría de la serie (largo, paso, superposición) se saca de las fechas de los runs
(`ventanas.geometria`). Se avisa si las ventanas no son regulares o si entre una y otra
quedan días sin cubrir; que se superpongan no es un aviso.

## Cómo se usa

Desde `backend/`, con el `.venv` y la base arriba (lee de `localhost:3306`):

```bash
# Dos runs sobre el mismo período: ¿las palabras reencuentran lo que saben los mensajes?
python -m lib.topic_evolution control --a 13 --b 15

# Una serie, en orden cronológico (el orden sale de la fecha de inicio de cada run)
python -m lib.topic_evolution serie --runs 16,13,25,33 --salida ../Exp/salida
```

`serie` imprime las ventanas, los eventos y las corrientes más largas; si las ventanas se
superponen, también el acuerdo de las palabras con los mensajes y la comparación sin
superposición. Con `--salida` guarda todo en JSON. `--salto` cuenta ventanas, no semanas. Opciones: `--metodo`, `--umbral` (0,30), `--salto` (1),
`--corrientes` (`conectadas` o `mutuas`), `--stopwords` y `--sin-filtro-ruido`.

Desde Python: `from lib.topic_evolution import analizar, leer_serie`.

## En el front

La pestaña **Evolución** (grupo Evaluación del sidebar) (`frontend/pages/Evolucion.py`) tiene tres partes:

- **Nueva serie**: nombre, período, largo de la ventana y superposición (6 y 3 por
  defecto), snapshot, idiomas y redes sociales, modelo y sus parámetros (copiados de una instancia o los
  del modelo), pipeline y dónde corre (local o cluster). La vista previa muestra las
  ventanas y cuántos mensajes tiene cada una, y avisa si alguna queda chica. Se puede
  crear solo la primera ventana para probar el preprocesamiento y el modelo.
- **Series**: el avance de cada serie, el botón para crear las ventanas que faltan y
  el que la carga en el análisis.
- **Analizar**: se eligen los runs (o una serie), se pide el cálculo y se ve por corriente
  (mapa de calor de los temas por ventana y detalle de cada uno), como tendencias
  (ridgeline y ranking de las corrientes por ventana), por foro y red social,
  como flujo entre ventanas, como eventos y por ventana. Si las ventanas se superponen,
  arriba van la comparación con la misma serie sin superposición y el acuerdo de las
  palabras con los mensajes.

La API (`backend/api/evolucion.py`) crea las series (`POST /evolucion/series`, con
`generar_ventanas`). Con `foros` (lista de `id_f`), la serie corre solo sobre esos foros:
cada run lo lleva en `params_r["foros"]`, el mismo filtro que entiende el resto de los
runs. Elegir una red social en la pestaña es elegir todos sus foros. La clave entra en la
configuración de la serie solo cuando hay filtro, así que las series anteriores no
cambian. Además, la API calcula el análisis, de solo lectura, en `POST /evolucion/analizar`
con `reporte.armar_reporte`, que arma todo lo que dibuja la página: las corrientes con su
volumen (mensajes distintos), sus palabras y su desglose por red y foro por ventana (de
`crud.topic_counts_by_source`, la misma consulta del Sankey de Tópicos), los eventos con
nombres legibles, las advertencias de la serie (configuraciones distintas del modelo,
ventanas irregulares o con huecos, tamaños muy distintos), los acuerdos y la comparación
sin superposición. La API necesita numpy, que se agregó a `api/requirements.txt`: hay
que reconstruir su imagen (`docker compose build api`).

La primera lectura de cada run es en frío y puede tardar (con 4 runs, 70 segundos mientras
otro proceso usaba la máquina); después, la serie entera se calcula en un par de segundos.

## Qué se comprobó

- **Datos inventados** donde se conoce la respuesta: un tema que persiste, uno que
  muere, uno que nace, uno que falta una semana y vuelve, una división y una
  fusión. Sale todo bien, y el centrado baja el parecido entre «fútbol» y «política»
  de 0,81 a 0,00 cuando comparten stopwords dominantes.
- **Datos inventados con ventanas superpuestas** (6 ventanas de 6 días que avanzan de a
  3): el mismo tema en dos ventanas da 1 por mensajes, el volumen de un tema que dura
  todo el período es el de sus mensajes distintos (no el doble), el tema que aparece y
  el que se termina nacen y mueren en la ventana correcta, y las palabras aciertan el
  par de los mensajes en todos los pares superpuestos. Sin superposición, la misma serie
  da tasas de nacimiento y muerte de 14 a 17 % contra 6 % con superposición.
- **Control con datos reales, misma ventana** (BERTopic, runs 13 y 15, 15 al 21 de
  marzo de 2020, 140 y 130 tópicos): de los 123 tópicos con un par claro por
  mensajes, la medida por palabras acierta el mismo par en el **98,4 %** (121), y en
  el 100 % entre sus tres primeros. Ojo: son dos entrenamientos casi iguales sobre
  los mismos datos, el caso favorable. Valida que las palabras reencuentran lo que
  los mensajes ya saben, no que el método aguante tópicos que cambian de semana a
  semana.
- **BERTopic en cuatro períodos distintos** (runs 16, 13, 25, 33, de instancias y
  ventanas distintas, sin respuesta conocida): las corrientes más largas son temas
  reales (video/YouTube, Venezuela, noticias, fútbol, China, policía, liceo y
  facultad, votos y elecciones, feminismo). Es sólo una mirada a ojo.

- **Las dos formas de armar corrientes** (combinado, umbral 0,30, salto 1). En BTM (`covid
  btm50 v2 6-3`, 400 tópicos), la corriente más grande pasa de 165 tópicos a 8, las
  persistentes de 37 a 85, los mensajes cubiertos del 94 % al 88 % y los temas que nacen del
  33 % al 48 %. En BERTopic (`covid 6-3`, 1.493 tópicos), la más grande pasa de 54 a 8, las
  persistentes de 247 a 312, los mensajes del 90 % al 88 % y los que nacen del 33 % al 39 %.
  Son dos series de un solo período.

- **Los vínculos que saltean una ventana** (salto 1). En BTM con el método combinado
  (`covid btm50 v2 6-3`), entre ventanas seguidas el promedio con los mensajes baja el
  parecido del mejor par de 0,54 a 0,38, mientras que el salto no comparte mensajes y se mide
  solo por palabras. Por eso muchos temas que seguían saltaban una ventana. Sin la regla de no
  unirlos, los saltos eran el 7 %, el 33 % y el 46 % de los vínculos con umbral 0,30, 0,40 y
  0,50. La regla descarta 18, 60 y 51 pares, y deja el 2 %, el 9 % y el 22 %. Los temas que
  se abren pasan de 69 a 64, de 34 a 17 y de 20 a 4; los que nacen, del 29 % al 33 %, del 45 %
  al 55 % y del 57 % al 68 %; los mensajes en corrientes persistentes, del 96 % al 94 %, del
  91 % al 84 % y del 86 % al 73 %. En BERTopic (`covid 6-3`) descarta 7, 5 y 2 pares, y casi
  nada cambia. Solo por palabras no descarta ninguno: ahí un tópico sin vínculo no tiene par
  en la ventana siguiente.

## Cuándo no sirve

- **Modelos sin stopwords.** Los runs de BTM de prueba (pipeline sin quitarlas)
  tienen tópicos cuyas 10 palabras son todas stopwords: no hay con qué vincularlos.
  La librería no inventa nada: los marca «sin contenido», no los vincula y lo avisa
  en `advertencias`. Hay que correr BTM con el pipeline «Bolsa de palabras» (con
  stopwords fuera).
- **Ventanas confusas.** Si los tópicos de una ventana se parecen demasiado entre sí
  (parecido medio ≥ 0,15, o ≥ 15 % de los pares sobre el umbral), también avisa.
- **Series con instancias distintas.** Cambia la granularidad (en las pruebas de
  arriba, de 15 a 136 tópicos por ventana) y los nacimientos y muertes son en buena
  parte un artefacto.

## Lo leído queda en memoria

Analizar una serie es casi todo leer los runs: con 52 ventanas semanales, de unos 23 s, 18 son
traer sus tópicos y sus mensajes. Lo leído de cada run en FINISHED queda en memoria (`cache.py`),
así que volver a analizar la misma serie con otro umbral, otro método o sin el filtro de ruido
tarda de 3 a 5 s en vez de 23 a 25 (medido en noviembre de 2026 sobre la base real).

No muestra datos viejos. La clave incluye el run, su instancia y cuántas asignaciones tiene: la
recolección puede borrar mensajes de un run terminado, y si cambió la cuenta se vuelve a leer. Se
entregan copias, porque el análisis marca los tópicos en el lugar. Guarda hasta 60 runs (el máximo
de ventanas de una serie), que ocupan unos 300 MB en el proceso de la API, y se vacía al reiniciarla.

## Archivos

```
topic_evolution/
├── tipos.py          # Ventana y TopicoVentana
├── ventanas.py       # generar las ventanas de una serie y su geometría
├── similitud.py      # las medidas de parecido
├── vinculos.py       # vínculos, eventos, corrientes, `analizar` y la comparación sin superposición
├── diagnosticos.py   # tópicos sin contenido y ventanas confusas
├── controles.py      # acuerdo de las palabras con los mensajes
├── lectura.py        # leer ventanas de la base, en solo lectura
├── cache.py          # lo leído de cada run terminado, para el análisis siguiente
├── reporte.py        # el reporte que consume el front (corrientes, fuentes, eventos)
└── __main__.py       # el comando
```
