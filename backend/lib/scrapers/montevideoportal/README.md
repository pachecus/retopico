# lib/scrapers/montevideoportal

[← Volver al índice](../../../../README.md#mapa-de-la-documentación)

El foro es una **sección del portal** —Noticias, Deportes, Pantallazo—, el hilo
un **artículo** y los mensajes los **comentarios**. `external_id_f` es el tramo
de sección de la URL canónica, tal cual: `Ciencia-y-Tecnologia`.

**Trae su propio recorrido**, como Reddit. El porqué está abajo.

## No hay catálogo: se camina por id

Este es el punto que define todo el diseño. El portal **no ofrece ninguna forma
de listar artículos viejos**:

- Las secciones no paginan. `/acategoria.aspx?310` hace 302 a
  `/categoria/Noticias-310` y el redirect **descarta el query string**, así que
  `?page=2`, `&page=2`, `/2`, `?pag=2` y `?p=2` devuelven todos la misma página:
  nueve links de los últimos días.
- `sitemap.xml` y `rss.xml` contestan **403** de Cloudflare.
- El buscador está bajo `Disallow: /LuceneIndex/`.

Lo que sí hay es que los ids `uc` son **correlativos y crecen con la fecha de
publicación** —en grande; al id se entreveran, y eso importa: ver «El primer
diseño, y por qué se cayó»—, y `auc.aspx?<uc>` resuelve cualquiera. Así que el catálogo se fabrica: se
bisecta dónde empieza y termina el año, y se sondean los ids uno por uno.

Sondear es barato. Un id que no existe contesta `null` en **4 bytes**; uno que
existe devuelve de una la primera página de comentarios, que es lo que se iba a
pedir igual. La sonda *es* la página 1.

### El espacio de ids tiene un agujero

Entre **~400.000 y ~665.000 todos los ids dan 404**. Abajo de 400.000 el archivo
sigue —300.000 es de 2016, 50.000 de 2007—, así que en algún momento hubo una
renumeración. La bisección arranca en 665.000 para no caer adentro.

Un cuarto de los ids existen pero no son artículos: galerías, videos, cosas sin
JSON-LD. Para la bisección son «acá no hay fecha» y se saltean hacia arriba.

## Los comentarios salen por JSON, no por navegador

`MVD.CMS.ComPag.pag(N)` —la función que el sitio usa para paginar— no hace más
que esto:

```
POST /ancomgetpag.aspx     uc=963673&pag=3&order=F
→ {"cantComs":76,"nroPag":3,"cantPag":8,"coms":[
     {"id":81,"nick":"...","date":"30/05/2026 09:02:41",
      "usr":1301797,"txt":"...","pos":13,"neg":0,"vis":1}, ...]}
```

Anda con un POST pelado: **sin navegador, sin cookies, sin sesión, sin
`Referer`**. Son 10 comentarios por página y no hay forma de pedir otra cantidad.
`order=F` es fecha descendente y es el default; `order=C` ordena por valoración.

Por eso este scraper es de `requests`, como GameOver o ForoBolso, y no de
navegador como X.

## La ficha cuesta un pedido, y se paga una sola vez

`HEAD auc.aspx?<uc>` devuelve un 302 cuyo `Location` trae la sección y el slug:
alcanza para las dos cosas y no baja cuerpo. Pedirlo para los 33.000 ids en cada
corrida sería tirar un tercio del presupuesto, así que se pide **sólo para los
artículos que todavía no están en la base**.

Un artículo sin título legible entra como `uc720176`. Uno **sin sección** no se
crea: no hay foro donde ponerlo, y se deja para la corrida siguiente. Son el
1,25 % de los ids y ninguno con comentarios.

## Por qué el foro es la sección, y por qué eso obliga a un recorrido propio

La URL canónica que devuelve el 302 trae la sección en el primer tramo:

```
/Deportes/Penarol-gano-el-clasico-uc720059
 ^^^^^^^^
```

O sea que la sección **sale del mismo pedido que el título**, sin costo extra. Es
la taxonomía del propio portal y el análogo de un subreddit o una categoría de
ForoBolso. Sobre los 24.314 hilos de 2019, seis secciones concentran el 99,9 %:
Noticias 47 %, Deportes 26 %, Pantallazo 14 %, Ciencia y Tecnología 5 %, Archivo
5 %, Tiempo libre 4 %. Otras cuatro suman 27 hilos (medido en octubre de 2026).

El problema es que `recorrer()` le pide al adaptador **los hilos de un foro**, y
acá no se sabe a qué sección pertenece un artículo hasta pedirlo. Contestar «los
hilos de Deportes» obligaría a recorrer los 33.732 ids del año, y hacerlo una vez
por sección lo multiplicaría por seis.

Por eso el scraper pasa su propio `caminar` a `correr()`, que es para lo que ese
parámetro existe —Reddit hace lo mismo porque llega como un stream por fecha—.
Se camina el año una sola vez y cada artículo se guarda en el foro que le toca.

Los foros se cierran **todos juntos al final** y sólo si la caminata llegó
entera. Mientras el paseo no termine ninguna sección está cubierta, y marcarla
antes haría que la frontera del corpus mienta.

### Las secciones no son un conjunto fijo

Entre 2019 y 2026 aparecieron `Gastronomia`, `Beat`, `En-Perspectiva`,
`Columnistas`, `Modo-saludable`, `Especiales` y varias más: 10 secciones en la
banda de 2019, 11 en la de 2021, 13 en la de 2023.

Una sección desconocida **se da de alta sola**, y queda anotada en el log como
`seccion_nueva`. Es lo único que no pierde artículos el día que el portal invente
otra. El nombre visible sale de `NOMBRES` si está, y si no de cambiar los guiones
por espacios.

### Agregarla a mano desde el front

Se puede, pero **no es lo mismo que en las otras redes**. Ahí el foro es una
entrada del scraper: sin la fila, ese subreddit no se visita. Acá la caminata
recorre el año entero igual y el foro es sólo el cajón donde cae el artículo, así
que la fila no agrega material: lo que hace es adelantarse a la que se iba a
crear sola.

El identificador tiene que ser el tramo de la URL **exacto**. El ruteo compara
así que `Gastronomía` con tilde no recibe un artículo nunca. Para que eso no
quede invisible, al cerrar la corrida cada foro sin un solo hilo sale como
`foro_sin_articulos`. No es un error —una sección real puede no tener artículos
comentados ese año— pero se ve.

El nombre sí se arregla solo: `preparar()` lo compara contra `NOMBRES` en cada
corrida y lo corrige, así que el foro cargado a mano deja de mostrar el
identificador crudo en la pasada siguiente, y ampliar `NOMBRES` también acomoda
los que ya existen.

### Y tampoco son estables por artículo

`Archivo` es el 7,8 % de los artículos de 2019 pero el 0,7 % de los de 2026: el
portal **manda contenido viejo ahí con el tiempo**. O sea que la sección de un
artículo puede cambiar entre dos corridas.

Por eso `preparar()` carga los hilos conocidos de **toda la red** y no de un
foro. Si se lo buscara sólo en el foro de su sección de hoy, el artículo que se
mudó no se reconocería, se crearía un hilo nuevo al lado del viejo y sus mensajes
entrarían **duplicados** —`ux_thread_externo` es único sobre
`(id_f, external_id_t)`, no sobre `external_id_t` solo—. Buscándolo en toda la
red se lo encuentra donde esté y se queda ahí: el foro dice dónde estaba la
primera vez que se lo vio, no dónde está hoy.

### El primer diseño, y por qué se cayó

Antes el año se partía en doce **meses** bisecados. No sirve: **los ids siguen la
fecha en grande pero no al id**. En la frontera de julio de 2019 hay diez ids con
junio y julio entreverados:

```
722908  2019-06-30
722909  2019-07-01   <- la bisección puede cortar acá
722911  2019-06-30
722916  2019-07-01
722918  2019-06-30   <- o acá
```

Dentro de esa zona el resultado depende de por dónde pasó la bisección, y un
fallo de red que corra un paso alcanza para moverla: el artículo se cambiaba de
foro entre corridas, con el hilo duplicado de arriba.

De la bisección hoy sólo dependen las **puntas** del año, y ahí lo peor que pasa
es que un artículo del borde entre en una corrida y no en la siguiente. Eso no
duplica nada.

### El año se camina con 25 ids de margen para cada lado

Porque en los bordes las fechas se entreveran. En la frontera de 2023, por
ejemplo:

```
841955  2023-01-01   <- artículo de 2023...
841957  2022-12-31
841958  <- ...pero el corte del año queda acá
```

Sin margen ese artículo se camina durante la ventana 2022 —donde sus comentarios
de enero quedan afuera del filtro— y nunca durante la 2023, porque está por
debajo del rango. Sus comentarios no se recolectan jamás. Son unos pocos
artículos por frontera, del orden de 50 mensajes contra 550.000, pero es pérdida
silenciosa.

Con el margen los años consecutivos se pisan 50 ids y el artículo se visita en
los dos. No se duplica porque `preparar()` busca el hilo en toda la red y lo
encuentra; lo que sobra del margen lo descarta el filtro de la ventana.

Lo que **sí** queda afuera es el artículo de diciembre de 2018 con comentarios de
enero de 2019, porque 2018 está fuera del alcance del corpus. Es poco: la cola de
comentarios de este portal es casi nula —el span entre el primero y el último es
de **0,77 días en la mediana y 2,94 en el percentil 90**—, y de 405 artículos
muestreados en cuatro bandas de años distintos, **uno solo** tenía su comentario
más nuevo en un año posterior al de publicación.

## Qué entra al corpus

El texto que escribió la persona, con los `<br>` como saltos y el resto del
marcado podado. Las menciones vienen como un `<a>` al perfil y queda el nick, que
es lo que se leía.

**Los comentarios con `vis:0` entran.** No son moderación ni calidad del
comentario: es una marca de **reputación del autor** a nivel portal. Se verificó
por dos caminos: de 297 usuarios con tres o más comentarios, los 297 tienen el
flag constante y **ninguno** lo tiene mezclado; y el flag no sigue a los votos
del comentario —hay `vis:0` con 33 a favor y 22 en contra, y `vis:1` con 54 en
contra—. El propio sitio los muestra plegados con la etiqueta «(Baja valoración
en el Portal)» y se abren con un clic.

Excluirlos no sacaría comentarios malos: sacaría a 41 personas enteras de 977,
con sus comentarios bien recibidos incluidos. Para un modelo de tópicos eso es
peor sesgo que dejarlas.

No es el caso de ForoBolso, donde se descartan los **borrados** porque el foro
dejó de mostrarlos. Acá el portal los sigue sirviendo enteros.

Los comentarios moderados de verdad no llegan nunca: son los huecos en la
numeración de `id` dentro del hilo.

## La revisión: `cantComs:mayor id de la página 1`

Las dos mitades salen de la sonda, sin un pedido extra. Ninguna sola alcanza:

- El **conteo** no se mueve si borran uno y agregan otro.
- La **fecha** del más nuevo tampoco sirve: `order=F` no sale estrictamente
  ordenado —26 de 30 hilos—, así que el primero de la página 1 no siempre es el
  más reciente. Es lo que usan ForoBolso y GameOver, y acá sería peor.
- El **id** del comentario es un contador por artículo que sólo sube, con huecos
  donde borraron y sin reusarlos. Un comentario nuevo lo mueve siempre, así que
  el par no puede quedarse quieto con actividad nueva.

Una **edición** sin comentario nuevo no mueve ninguno de los dos y no se detecta:
el mismo límite que las otras seis redes.

## Hay que deduplicar por id, y no es teórico

El endpoint pagina sobre una lista que se mueve, así que el mismo comentario
aparece en dos páginas cuando alguien postea a mitad de la caminata. En una
pasada de 202 hilos el dedup por `id` saltó **29 veces**. La deduplicación es por
id de comentario y **nunca por texto**: dos personas pueden escribir lo mismo en
el mismo segundo y son dos mensajes.

Por lo mismo, `cantComs` no es verdad de terreno: de 30 hilos bajados enteros,
uno entregó 93 declarando 97 y otro 106 declarando 102. La revisión se compara
contra la guardada, no contra lo recolectado.

## El 403 se saltea, no es error

Cloudflare contesta 403 sobre el 1,25 % de los ids, siempre los mismos entre
corridas y sesiones distintas. **Ninguno de ellos tiene comentarios**: 0 de 275
artículos comentados dio 403 en una muestra de 400 ids.

Aun así se trata como «no hay título» y «no hay fecha», nunca como fallo. Si
contara como error, `cerrar_foro` no avanzaría la marca y el foro no cerraría
limpio jamás.

## Una `Session` por hilo, o la fuente parece diez veces más lenta

Los pedidos van de a lotes concurrentes. Con `CONCURRENCIA = 4` la fuente da unos
40 pedidos por segundo; con 8 llega a 83 y con 12 baja a 55. Se usa 4 porque
alcanza y de sobra: no hay razón para apretarla hasta el pico.

**Compartir una sola `requests.Session` entre los hilos tapa todo esto en ~11
pedidos por segundo**, porque el pool de conexiones de `urllib3` serializa. Se
midió así por error la primera vez y parecía un límite de la fuente que no
existe. De ahí que `_sesion()` sea por hilo.

## Presupuesto

Para 2019 son **33.732 ids** (`uc` 706.218 a 739.949). De cada 100: unos 10 no
existen y unos 70 tienen comentarios, a un promedio de ~23 por artículo
comentado.

| | Pedidos | Se repite |
| --- | --- | --- |
| Bisección de las dos puntas del año | ~170 | cada corrida |
| Sonda por id (= página 1) | 33.732 | cada corrida |
| Páginas de comentarios extra | ~40.000 | sólo si cambió la revisión |
| `HEAD` de la ficha (sección + título) | ~25.000 | una vez por hilo, para siempre |

La primera corrida de un año son unos 99.000 pedidos y entra en la franja de
2 h. Las siguientes cuestan las sondas y poco más.

Si igual no entra, `PlazoVencido` cierra en `INTERRUPTED`, el foro queda sin
marcar y al día siguiente sigue: los hilos ya bajados se saltean por revisión.
