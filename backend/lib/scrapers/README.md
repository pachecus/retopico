# lib/scrapers

[← Volver al índice](../../../README.md#mapa-de-la-documentación)

Un scraper por red social, sobre una base común. Es una librería, no un
contenedor: la importa [`orchestrators/scraping`](../../orchestrators/scraping/README.md),
que es quien decide cuándo corre cada uno. Acá vive el cómo.

| Red | Foro, hilo y mensaje | Fuente | Recorrido |
|---|---|---|---|
| [`youtube/`](youtube/README.md) | Canal, video, comentario | Data API, con cuota | `recorrer()`, con un refresco antes |
| [`gameover/`](gameover/README.md) | Subforo, tema, post | HTML del foro | `recorrer()` |
| [`uruguaymilitaria/`](uruguaymilitaria/README.md) | Subforo, tema, post | HTML del foro | `recorrer()` |
| [`forobolso/`](forobolso/README.md) | Categoría, tema, post | API de NodeBB | `recorrer()` |
| [`x/`](x/README.md) | Cuenta, tweet, respuesta | API interna y navegador | `recorrer()` |
| [`reddit/`](reddit/README.md) | Subreddit, post, comentario | Dumps y API de Arctic Shift | Propio |
| [`montevideoportal/`](montevideoportal/README.md) | Sección, artículo, comentario | Endpoints JSON del portal | Propio |

Las siete guardan en las mismas tres tablas —`forum`, `thread` y `messages`—,
así que el resto del sistema no distingue de qué red viene un mensaje.

## El contrato con el orquestador

Cada red expone `ejecutar(session, id_sm, log, plazo)`:

- **`session`** llega con el schedule ya en `RUNNING` y commiteado. El scraper
  commitea sus propios lotes.
- **`id_sm`** sale del schedule, no de una constante.
- **`plazo`** es cuándo vence la franja del job, o `None`. Se chequea entre
  hilos, nunca a mitad de uno.

Cómo termina decide el estado del job:

| Cómo sale | Cierra en |
|---|---|
| Vuelve sin excepción | `FINISHED` |
| `ScraperInterrumpido` (cuota agotada o franja vencida) | `INTERRUPTED`, que vuelve solo a `READY` en el reset diario |
| Cualquier otra excepción | `ERROR`, que es terminal |

Esas tres salidas están escritas una sola vez, en `base.correr()`. Repetidas en
cada red, tarde o temprano una se olvida el resumen en el camino de error, u
otra atrapa de más y convierte un `ERROR` en `FINISHED`.

## Qué pone cada red y qué pone `base.py`

Cada red escribe un `Adaptador` con tres métodos, y nada más:

| Método | Qué devuelve |
|---|---|
| `resolver(foro)` | Confirma que el foro existe y devuelve su nombre actualizado. |
| `hilos(foro)` | El catálogo del foro: sus hilos, cada uno con su revisión. |
| `mensajes(hilo, ventana)` | Los mensajes del hilo y si se lo pudo traer completo. |

Y dos opcionales: `metricas()`, lo que la red quiera sumar al resumen de la
corrida, y `guardado(hilo)`, argumentos extra para `Corrida.guardar()` del hilo
recién leído. YouTube usa el segundo para reconciliar sobre todos los años
recolectados en vez de la ventana.

El nombre es el patrón: un adaptador no scrapea, traduce una fuente a esa
interfaz. Todo lo demás lo pone `base.py`:

- **La ventana del corpus.** Se lee de `config` al abrir la corrida. El filtro lo
  aplica `crud.insertar_mensajes`, no cada red.
- **La atomicidad de las marcas.** `Corrida.guardar()` escribe los mensajes de un
  hilo y cierra el hilo en una sola transacción. Si la marca avanzara sin los
  mensajes, la corrida siguiente los daría por bajados y se perderían en
  silencio.
- **La reconciliación.** Cada hilo se relee entero y se agrega sólo lo que falta,
  comparando cantidades: si la fuente trae siete copias de un texto y hay seis
  guardadas, entra una. No se borra ni se reemplaza nada. La excepción es
  YouTube, que además borra lo que la fuente ya no trae: `guardar()` lo hace
  cuando recibe un `rango` (ver el [README de YouTube](youtube/README.md)).
- **Saltear lo que no cambió.** `Corrida.al_dia()` deja pasar un hilo sin abrirlo
  si su última pasada terminó, fue bajo la ventana vigente y la fuente sigue
  informando la misma revisión.
- **El orden de los foros.** Primero el que hace más que no se completa. Sin esa
  rotación, una corrida que siempre se corta en el mismo lugar no llegaría nunca
  a los últimos.

### La revisión

Es lo que la fuente dice sobre cuánto contiene un hilo: un conteo, una fecha de
última actividad, o las dos cosas juntas. Se guarda en `external_rev_t` y se
compara por igualdad contra la que informa el catálogo; nadie la interpreta. Qué
usa cada red como revisión está en su README.

### Las que no entran en el molde

`recorrer()` sirve a las fuentes que tienen un catálogo por foro y se paginan.
Reddit y Montevideo Portal no lo tienen, así que le pasan su propio recorrido a
`correr()` por el parámetro `caminar`. Heredan igual la ventana, la
reconciliación, las marcas y el contrato de las tres salidas.

## El registro

`registro.py` dice qué scraper corresponde a cada red. La clave es el `name_sm`
de la red, normalizado a minúsculas, y no el `service_s` del schedule: ese se
escribe a mano en el frontend y es sólo una etiqueta.

Una red sin scraper registrado **lanza**: el job cierra en `ERROR` y se ve, en
vez de darse por terminado sin haber corrido.

## El idioma

`lang_detect.py` clasifica cada mensaje al insertarlo, con `py3langid`, y guarda
el idioma y su probabilidad en `language_m` y `language_probability_m`. Es
compartido por todas las redes.

Si el clasificador no está instalado o no resuelve, los dos campos quedan en
NULL y la corrida sigue. Nunca se inventa un idioma: un NULL dice «no se pudo»,
y un idioma inventado es ruido que después nadie distingue.

## Agregar una red

1. Una carpeta con `adaptador.py` (el `Adaptador`, la constante `RED` y
   `ejecutar`) y `cliente.py` (todo lo que sabe de HTTP y de parseo).
2. Su alta en `registro.py` y en `__init__.py`.
3. Su fila en `social_media`, con el mismo nombre que `RED`, y sus foros en
   `forum`.

Agregar un foro a una red que ya existe es insertar una fila en `forum`, desde
el frontend. No se toca código.
