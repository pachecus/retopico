# lib/scrapers/youtube

[← Volver al índice](../../../../README.md#mapa-de-la-documentación)

El foro es el **canal**, el hilo el **video** y los mensajes los **comentarios**
con sus respuestas. Los canales se leen de `forum`: `external_id_f` es el handle
con el que se consulta la API —también acepta el id del canal— y `name_f` el
título que la API devuelve. Agregar un canal es insertar una fila, no tocar
código.

**Usa `recorrer()`.**

## La cuota manda

Se habla con la Data API de YouTube, que cobra en unidades y tiene un límite
diario **por proyecto de Google Cloud**. Es la única red donde quedarse sin
presupuesto es lo esperable casi todos los días.

Las keys se leen de `YT_API_KEY_1`, `YT_API_KEY_2`, … numeradas desde 1 y sin
saltos. Cada una tiene que ser de un proyecto distinto: dos del mismo proyecto
comparten cupo y no suman nada. El cliente lleva la cuenta de lo que gasta cada
una, hasta `CUOTA_POR_KEY` unidades, y rota sola a la siguiente al agotarla.

| Pedido | Cuesta |
|---|---|
| Resolver un canal | 1 unidad |
| Una página del catálogo, 50 videos | 1 unidad |
| El conteo de comentarios de esos 50 videos | 1 unidad |
| Una página de comentarios, 100 hilos | 1 unidad |
| Una página de respuestas de un hilo, 100 | 1 unidad |

Cuando no queda ninguna key con presupuesto, la corrida sale por
`ScraperInterrumpido` y el job cierra en `INTERRUPTED`, que el reset diario
devuelve a `READY` sin que nadie lo toque. Al día siguiente sigue donde quedó.

El contador propio arranca en cero cada corrida, pero el de Google es acumulado
por día. Por eso, si Google contesta que la cuota se agotó aunque al cliente le
sobre, también rota.

## La revisión: el conteo de comentarios

Sale junto con el catálogo: se pide la página de 50 videos y enseguida el conteo
de esos mismos 50. Si el conteo no se movió, el video se saltea sin abrirlo.

**Los videos publicados después de la ventana se descartan sin pedir su
conteo**: un comentario no puede ser anterior a su video. Los anteriores a la
ventana sí se miran, porque un video viejo puede recibir comentarios nuevos en
cualquier momento.

## Un video se recorre entero

No se puede cortar por posición. La API ordena los hilos de comentarios por la
fecha del comentario de tope, así que una respuesta reciente puede colgar del
hilo más viejo del video, y el comentario fijado va primero sin importar su
fecha. Ningún margen de páginas es seguro.

Como un video grande son miles de páginas, si la cuota o la franja se acaban a
mitad de uno no se pierde lo recorrido: se guarda lo que se lleva, el video
queda marcado como incompleto y recién ahí se corta la corrida.

Un video con los comentarios desactivados contesta un 403 que no es de cuota. Se
distingue del otro y se trata como un video sin comentarios, no como un error.

## Los errores de red

Los errores transitorios —timeout, SSL, conexión reseteada— reintentan el mismo
pedido con pausa creciente, en vez de tirar abajo una corrida de horas. Van
aparte de los de cuota, que rotan de key.

Cada pedido tiene timeout de socket. Sin él, una conexión que se cuelga deja el
proceso esperando para siempre.
