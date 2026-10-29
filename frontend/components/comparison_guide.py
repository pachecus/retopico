"""
Componente: cómo leer cada gráfico de la página Comparar runs.

Sólo textos, sin Streamlit ni API, igual que `metric_guide.py`: la página los
muestra en un expander «Cómo leer este gráfico» debajo de cada gráfico que no
se lee solo. La tabla, las barras por métrica y «Cómo se hizo» no tienen; las
coordenadas paralelas, que van debajo de la tabla, sí.

Si un gráfico cambia, se actualiza acá y en la sección «Comparar runs» del
README del frontend.
"""

EXPANDER = "Cómo leer este gráfico"

GUIDES = {
    "hyper": """
Cada punto es un run; la línea une el promedio de los runs que tienen el mismo valor
en el eje x.

- **La pendiente** dice cuánto cambia la métrica cuando cambia el hiperparámetro.
  Plana: ese hiperparámetro casi no influye en esa métrica.
- **Líneas paralelas** (con «Separar en líneas por»): el otro hiperparámetro corre la
  métrica hacia arriba o hacia abajo, pero no cambia el efecto del primero.
- **Líneas que se cruzan:** el mejor valor de uno depende del otro. No hay un «mejor
  `num_topics`» suelto: hay una mejor combinación.

**Cuidado:** si además cambia un tercer hiperparámetro que no está en el gráfico, cada
punto de la línea es un promedio que lo mezcla. Mirá en «🧾 Cómo se hizo» qué más
cambia entre los runs.
""",
    "pairs": """
Cada punto es un run, ubicado según sus valores en las dos métricas. Los ejes dicen
de qué lado es mejor cada una. Hay hasta tres líneas:

- **Blanca (punteada): el frente de Pareto.** Une los runs que ningún otro supera en las dos
  métricas a la vez, que son los que llevan etiqueta. No elige un ganador: dice entre
  cuáles conviene elegir, según qué métrica pese más. El tramo entre dos puntos no
  significa nada; sólo los une en orden. Si un run supera a todos, no hay línea.
- **Celeste (punteada), vertical: el azar del eje x.** El valor que daría el azar en esa métrica.
  Un run pegado a ella casi no le gana al azar.
- **Amarilla (punteada), horizontal: el azar del eje y.** Lo mismo para la otra métrica.

Las líneas de azar sólo aparecen en las métricas que tienen uno: NPMI (0) y lift (1).
Diversidad y similitud no.

Para qué sirve: un run puede inflar una métrica a costa de la otra (buena coherencia
repitiendo las mismas palabras en todos los tópicos). Mirarlas juntas lo deja a la
vista; por eso los atajos son los pares que la guía de métricas pide leer juntos.
""",
    "distribution": """
Cada punto es un tópico. La caja va del primer al tercer cuartil (la mitad de los
tópicos del medio), la raya de adentro es la mediana y los bigotes llegan hasta los
tópicos más extremos que no son atípicos.

- **Una caja alta** es un run con calidad despareja: tópicos muy buenos junto a otros
  muy malos.
- **Puntos sueltos muy abajo** son tópicos malos que el promedio de la tabla
  esconde. Pasá el mouse para ver sus palabras.
- **Mediana contra promedio:** si la raya está lejos de lo que dice la tabla, unos
  pocos tópicos extremos están moviendo el promedio.

El lift va en escala logarítmica: la distancia entre 1 y 2 es la misma que entre 10
y 20.
""",
    "alerts": """
Cada celda es la parte de los tópicos del run que tiene esa alerta, con cuántos son
entre paréntesis. Más claro, más tópicos.

- **Las filas no suman 100 %:** un tópico puede tener varias alertas a la vez.
  «Con alguna» cuenta cada tópico una sola vez.
- **Una alerta no descarta un tópico:** dice cuáles mirar primero. Los umbrales son
  fijos y salen de los primeros runs de BTM.
- **«Sin evaluar»** es que al run le falta la evaluación que esa alerta necesita: no
  quiere decir cero.

Qué mide cada alerta está en la Guía de métricas de 🖧 Tópicos.
""",
    "sizes": """
Cada línea es un run, con su color. El eje x es el puesto del tópico por tamaño, no su
número: el 1 es el tópico más grande de ese run, el 2 el segundo, y así. El eje y es
la parte de los mensajes del run que se llevó.

- **Arranca muy arriba:** el tópico más grande se quedó con buena parte de los
  mensajes. Suele ser un cajón de sastre que conviene mirar.
- **Cae a 0 antes del final:** el run usó menos tópicos de los que tiene. Los del
  final están casi vacíos y el modelo, en la práctica, tiene menos temas que su K.
- **Baja suave y llega al final:** reparte los mensajes de forma pareja entre todos
  los tópicos.
- **Una cola larga y casi plana cerca de 0:** muchos tópicos con muy pocos mensajes,
  de métricas ruidosas (la alerta «Marginal»).

Con K distintos las líneas tienen largos distintos. El grupo sin tópico no entra en la
línea: su porción va en la leyenda, y si es grande, una parte del corpus no quedó en
ningún tema.
""",
    "ranks": """
Cada celda es el puesto del run en esa métrica: el 1.º es el mejor, sea la métrica de
«más es mejor» o de «menos es mejor». Los empates comparten puesto.

**Cuidado:**

- **El puesto no dice cuánta diferencia hay.** Un 1.º y un 2.º pueden estar a 0.0001
  y un 2.º y un 3.º, muy lejos: mirá el valor de la celda antes de concluir.
- **El puesto medio pesa igual todas las métricas marcadas.** Si marcás las tres
  coherencias, la coherencia cuenta triple. Para un resumen parejo, dejá una por
  aspecto (una coherencia, la diversidad, el lift).
""",
    "parallel": """
Cada línea es un run, con su color, y cada eje una métrica (o un hiperparámetro,
antes de las métricas), con lo mejor arriba en todos. Arriba se eligen qué runs ver:
el color de cada uno no cambia al sacar otros, ni la escala de los ejes.

- **Líneas que no se cruzan** entre dos ejes: los runs mantienen su orden en las dos
  métricas.
- **Líneas que se cruzan:** un run gana en una a costa de la otra. Es lo que muestra
  Pares, para varias métricas a la vez.
- **Una línea que va arriba en todos los ejes** es un run que domina a los demás.

**Filtrar:** arrastrá sobre un eje para quedarte con los runs que pasan por ese tramo
(por ejemplo, los de mejor NPMI) y mirá en los ejes de hiperparámetros qué tienen en
común. Se pueden filtrar varios ejes a la vez; tocá el tramo para sacar el filtro.

**Cuidado:** sólo se ven los cruces entre ejes vecinos. Dos métricas lejos en la fila
pueden estar en tensión y no notarse.
""",
    "matching": """
Cada celda es cuánto se parecen un tópico de A (fila) y uno de B (columna). Más claro,
más parecidos.

- **Una diagonal clara:** los dos runs encontraron los mismos temas.
- **Una fila con varias celdas claras:** un tópico de A se partió en varios de B.
- **Una columna con varias:** varios tópicos de A se juntaron en uno de B.
- **Filas o columnas oscuras:** temas que encontró un solo run.

**Parejas mutuas:** cada uno es el más parecido del otro. Es el número que conviene
mirar: contar sólo un lado engaña, porque si varios tópicos de A son casi iguales, todos
encuentran pareja en el mismo tópico de B.

**Cómo se calcula la similitud**

Depende de qué elijas en «Similitud por». Las dos maneras dan un número entre 0 (nada
que ver) y 1 (lo mismo).

**Por palabras.** De cada tópico se toman sus 10 palabras principales, cada una con su
peso: cuánto la usa ese tópico. Dos tópicos se parecen según cuánto coincidan en esas
palabras, y coincidir en una palabra que pesa mucho en los dos cuenta más que coincidir
en una secundaria.

- Sin ninguna palabra en común dan 0.
- Con las mismas palabras en las mismas proporciones dan 1.
- Solo cuenta la palabra exacta: «elecciones» y «votación» son tan distintas como
  «elecciones» y «fútbol».

**Por ubicación (MiniLM o mpnet).** Un modelo de lenguaje ubica cada palabra en un
espacio donde las de sentido parecido quedan cerca: «elecciones» y «votación» quedan
juntas, aunque se escriban distinto. Cada tópico se ubica en el promedio de sus 10
palabras principales, contando más las que más usa. Dos tópicos se parecen si, vistos
desde el centro de todos los tópicos de los dos runs, quedan para el mismo lado.

- Se mide desde ese centro porque todos los tópicos hablan del mismo corpus, y vistos
  desde afuera cualquier par parecería similar (daría 0.7 u 0.8). Desde el centro, dos
  tópicos sin relación dan cerca de 0.
- El valor depende de qué dos runs compares: con otro par, el centro se mueve.
- Puede dar negativo, que es más distinto que 0. En el gráfico se pinta igual que 0.

**Cuál usar:** para dos runs del mismo modelo, las palabras alcanzan y no hay que
calcular nada. Para modelos distintos conviene la ubicación, porque cada modelo tiende
a llevar palabras distintas al top aunque hable de lo mismo.
""",
    "map": """
Cada punto es un tópico. Dos puntos cerca hablan de lo mismo, aunque sean de runs o de
modelos distintos.

- **Puntos de varios runs juntos:** un tema que encuentran todos.
- **Un grupo de un solo color:** temas que sólo encontró ese run.
- **Un run con todos sus puntos amontonados:** sus tópicos se parecen mucho entre sí.

**Cuidado:**

- **El porcentaje de los ejes** dice cuánto de la distancia real entra en el dibujo.
  Con poco, dos puntos pueden verse cerca sin estarlo: confirmalo en «🔗 Parejas» con
  la misma ubicación.
- **Las posiciones dependen de qué runs se eligieron:** si cambia la selección, cambia
  el mapa. Se comparan puntos dentro de un mismo mapa, no entre mapas.
- **No es una métrica:** no dice qué run es mejor.

En 3D, arrastrá para rotar y usá la rueda para acercar.
""",
}
