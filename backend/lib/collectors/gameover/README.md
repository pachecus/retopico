# lib/collectors/gameover

[← Volver al índice](../../../../README.md#mapa-de-la-documentación)

El foro es un **subforo** del sitio, el hilo un **tema** y los mensajes los
**posts**. Los subforos se leen de `forum`: `external_id_f` es el número con el
que se arman las URLs —acepta `76` y `f-76`— y `name_f` el nombre que devuelve
el sitio. Agregar un subforo es insertar una fila, no tocar código.

**Usa `recorrer()`.** Es el molde del que después salieron UruguayMilitaria y
ForoBolso, que son el mismo tipo de sitio.

## Se usan las dos vistas del foro

GameOver Uruguay es vBulletin, y ofrece cada hilo de dos formas. Se usa una para
cada cosa:

| Para | Vista | Por qué |
|---|---|---|
| El catálogo | La normal | Informa creación, respuestas y último mensaje de 200 hilos por pedido. La del `archive` da sólo id y título. |
| Los mensajes | El `archive` | 250 posts por página, fechas absolutas y sin las citas, que la vista normal repite dentro de cada respuesta. |

Sin los metadatos del catálogo no habría revisión ni forma de saltear: cada
corrida tendría que reabrir todos los hilos.

Que los mensajes salgan sin citas es lo que deja comparables a las redes entre
sí: el texto citado no se cuenta dos veces.

## La revisión: `respuestas:último mensaje`

Sale del catálogo, sin abrir el hilo. Ninguna de las dos mitades sola alcanza:
el conteo no se mueve si borran un post y agregan otro, y la fecha no se mueve
si dos caen al mismo tiempo.

El límite es que una **edición** sin post nuevo no mueve ninguna de las dos y no
se detecta.

Con la creación y el último mensaje de cada hilo, además, un hilo que no toca la
ventana se cierra sin abrirlo. Sale contado en el resumen de la corrida como
`hilos_sin_abrir`.

## Las fechas

El `archive` siempre las da absolutas, pero la vista normal escribe `Hoy` y
`Ayer`, y de ahí sale la mitad de la revisión. Se resuelven a una fecha real al
leerlas: si no, la revisión cambiaría sola de un día para el otro y el hilo se
reabriría sin haber cambiado.

Todas se guardan en UTC y sin huso, que es la convención de `date_m`. El
formato de 12 horas se convierte a mano y no con `%p`, que depende de la locale
del sistema: otra locale correría doce horas todos los PM sin que nada falle.

## Dos cosas del sitio que ya rompieron una corrida

- **Los emojis llegan partidos.** El foro es ISO-8859-1, así que un emoji viaja
  como dos entidades numéricas separadas, las mitades de un par UTF-16. Sueltas
  no se pueden codificar a UTF-8 y la base rechaza el lote entero. `recomponer()`
  las vuelve a unir antes de guardar.
- **Algunos redirects vienen mal codificados.** Los subforos con tilde en el
  nombre redirigen a una URL que el servidor manda en latin-1, y la librería de
  HTTP falla al seguirla. Se corrige con un hook que percent-encodea el destino
  antes del salto.

## Sin cuota

A diferencia de YouTube no hay cuota ni API keys: entre pedidos hay una pausa de
cortesía de dos segundos, y los errores transitorios (429 y 5xx) se reintentan.

Lo único que puede interrumpir una corrida es que se acabe la franja. En ese
caso cierra en `INTERRUPTED`, y el reset diario la devuelve a `READY` para
seguir donde quedó: los hilos ya bajados se saltean por revisión.
