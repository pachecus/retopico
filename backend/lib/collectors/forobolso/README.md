# lib/collectors/forobolso

[← Volver al índice](../../../../README.md#mapa-de-la-documentación)

El foro es una **categoría** del sitio, el hilo un **tema** y los mensajes los
**posts**. Las categorías se leen de `forum`: `external_id_f` es el `cid`
—acepta `25`, `c-25` y `cid=25`— y `name_f` el nombre que devuelve la API.
Agregar una categoría es insertar una fila, no tocar código.

Es la misma forma que GameOver y UruguayMilitaria, que son el mismo tipo de
sitio. **Usa `recorrer()`.**

## Corre sobre la API, no sobre el HTML

ForoBolso es NodeBB y su API pública alcanza para todo:

| Endpoint | Da |
| --- | --- |
| `/api/category/{cid}?page=N` | 20 hilos, con el conteo de posts y la fecha del último de cada uno |
| `/api/topic/{tid}?page=N` | 20 posts, con contenido y timestamps exactos |

No hace falta sesión ni API key. Sale más barato que los otros dos foros: las
fechas vienen como epoch en vez de `Ayer, 03:30 AM`, así que no hay fechas
ilegibles ni tramos sin hora que cuidar.

`postsPerPage` como parámetro **se ignora**: son siempre 20, y no hay forma de
pedir más.

## Sólo cuatro categorías se leen sin cuenta

De las 29 que existen, el visitante ve nueve y puede leer los mensajes de
cuatro: **9, 20, 25 y 33**, que son 47.629 posts, el 99 % de lo visible. Las
otras cinco visibles contestan **401** al abrir cualquier hilo, y las 20
restantes ni siquiera aparecen en `/api/categories`. Medido en septiembre de
2026.

El permiso es por categoría y parejo dentro de cada una: verificado con ocho
hilos al azar de cada una, sin un solo caso mezclado.

**En `forum` están cargadas las nueve visibles**, no sólo las cuatro. Una
cerrada cuesta un pedido por corrida —sus hilos quedan marcados y se saltean
desde la segunda—, y a cambio, el día que abran un permiso el contenido entra
solo.

El 401 se trata como el 404 —«esto no se puede traer»— y no como error. Lo
devuelven esas categorías y los tres hilos borrados del foro.

## El catálogo trae la revisión

`external_rev_t` es `posts:último post`, y sale del catálogo sin abrir el hilo.
Ninguna de las dos mitades sola alcanza: el conteo no se mueve si borran un post
y agregan otro, y la fecha no se mueve si dos caen en el mismo segundo. Es el
mismo caso que GameOver, y el mismo límite: una **edición** sin post nuevo no
mueve ninguna de las dos y no se detecta.

El conteo declarado y lo que se baja **no coinciden**, y no importa: `postcount`
incluye los borrados, y la revisión se compara contra la guardada, no contra lo
recolectado.

## La ventana se ubica por bisección

Los índices de los posts son contiguos y las fechas crecientes —lo declara
`topicPostSort` y se verificó bajando un hilo de 1.752 posts de punta a punta—,
así que la página `p` contiene los índices `[(p-1)*20, p*20-1]` y se puede
bisecar.

Arriba de `UMBRAL_BISECCION` páginas conviene: el hilo más largo son 390 páginas
y una ventana de 2025 ocupa las últimas. Para 2019 casi no se usa, porque 2019
son las primeras. Medido en septiembre de 2026.

La guarda es la de UruguayMilitaria: si la página anterior a la encontrada
también alcanza, la bisección se apoyó en un orden que la fuente dejó de
cumplir, y se vuelve a caminar desde la 1. Gastar pedidos es más barato que
perder mensajes en silencio.

## Qué entra al corpus

El texto que escribió la persona, y nada más. Se descartan tres cosas:

- **Las citas**, con su línea de atribución. Son el 33 % de los mensajes y casi
  el 29 % del texto: dejarlas haría que el modelo cuente dos veces lo mismo.
  GameOver ya baja de una vista sin citas, así que las redes quedan comparables.
- **Los borrados**, aunque la API los siga entregando con el texto entero. El
  foro dejó de mostrarlos.
- **Los que no dejan una palabra** después de podar: una imagen suelta, un tweet
  embebido. Son el 3,6 %.

Los porcentajes de esta sección se midieron en septiembre de 2026.

La atribución se poda sólo si el párrafo tiene la frase (`dijo en`) **y** un
enlace a un post o a un usuario. Cada condición sola se equivoca: hay quien
enlaza un post dentro de su propio texto y después cita —y ahí se perdería texto
suyo—, y el enlace al hilo citado a veces viene como texto pelado.

Los tres descartes se cuentan en `metricas()`, así la diferencia contra
`postcount` queda explicada en vez de parecer pérdida.

Queda un caso que **no se puede podar**: la cita que la fuente no marcó como
`blockquote` y quedó en un `<p>` común. Sin la marca, el texto citado es
indistinguible del propio y sólo se lo reconocería buscándolo en los demás
posts. Apareció una vez en 1.034 mensajes, y borrar el párrafo que sigue a toda
atribución costaría texto legítimo más seguido que eso.

## El sitio devuelve 502 seguido

Entre el 5 y el 15 % de los pedidos según el momento, en ráfagas de cuatro o
cinco seguidos. **No es un límite que nos apliquen**: no correlaciona con la tasa
—150 pedidos secuenciales fallan igual que seis en paralelo— y el reintento lo
recupera siempre. En la primera corrida real fueron 16 reintentos sobre 345
pedidos, sin perder una página. Medido en septiembre de 2026.

De ahí que los reintentos sean más y la espera más corta que en las otras redes.
Y de ahí que una página que falta dentro del rango que el hilo declaró se trate
como error y no como final: acá esa regla se dispara seguido.
