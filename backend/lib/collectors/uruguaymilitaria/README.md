# lib/collectors/uruguaymilitaria

[← Volver al índice](../../../../README.md#mapa-de-la-documentación)

El foro es un **subforo** del sitio, el hilo un **tema** y los mensajes los
**posts**. Los subforos se leen de `forum`: `external_id_f` es el `fid` —acepta
`29`, `f-29` y `forum-29`— y `name_f` la ruta que devuelve el sitio, por ejemplo
`Pasado / Ejercito Nacional`.

**Usa `recorrer()`.** Es el diseño de [GameOver](../gameover/README.md) con dos
diferencias que obliga el sitio: las fechas sin hora y la bisección.

## Las dos vistas del foro

UruguayMilitaria es MyBB 1.8. Igual que en GameOver, se usa una vista para cada
cosa:

| Para | Vista | Qué da |
|---|---|---|
| El catálogo | La normal | 20 hilos por pedido, con respuestas y último mensaje. |
| Los mensajes | El `archive` | 10 posts por página. |

El listado del `archive` da lo mismo que el catálogo pero sin las fechas, que
son la mitad de la revisión.

## La revisión: `respuestas:último mensaje`

La misma que en GameOver, con el mismo límite: una edición sin post nuevo no la
mueve y no se detecta.

Un hilo cuyo último mensaje es anterior a la ventana se cierra sin abrirlo.

## Las fechas sin hora

El foro escribe los mensajes de las últimas horas sin hora exacta: «5 horas».
**A esos no se les inventa un timestamp.** Al día siguiente el mismo mensaje
dice `Ayer, 03:30 AM`, y una resta que errara por un minuto lo haría entrar como
un mensaje nuevo, indistinguible de dos personas que escribieron lo mismo.

Lo que se hace es no guardarlos todavía y dejar el hilo **sin completar**. La
corrida siguiente lo vuelve a abrir, y para entonces la fecha ya es exacta y el
mensaje entra bien. Salen contados en el resumen de la corrida.

El resto de las fechas se guarda en UTC y sin huso, que es la convención de
`date_m`. El foro ya fecha en UTC, y escribe el mes primero.

## La ventana se ubica por bisección

Acá una página son 10 mensajes y no 250, así que caminar un hilo largo desde la
primera página cuesta muchos pedidos, y más cuanto más avanza la ventana. Arriba
de `UMBRAL_BISECCION` páginas se bisecta para ubicar la primera página que puede
tener mensajes de la ventana.

La bisección se apoya en que las fechas crezcan de una página a la siguiente, y
por eso lleva una guarda: si la página anterior a la encontrada también alcanza
la ventana, el orden no se cumplió y se vuelve a caminar desde la primera.
Gastar pedidos es más barato que perder mensajes en silencio.

Una página sin fechas legibles cuenta como que alcanza, por el mismo criterio:
equivocarse para ese lado cuesta pedidos, no mensajes.

## Cuándo un hilo no se da por completo

Además de las fechas sin hora, un hilo queda sin completar, y se reintenta en la
corrida siguiente, cuando:

- Falta una página dentro del rango que el propio hilo declaró.
- Una página no trae ningún post: el sitio pudo cambiar su HTML, y darla por
  buena haría que todo dejara de bajarse informando éxito.
- Hay fechas que no se pudieron leer.
- Se venció la franja a mitad del hilo.

## Sin cuota

No hay cuota ni API keys: hay una pausa de cortesía de dos segundos entre
pedidos, y los errores transitorios se reintentan. Un `INTERRUPTED` significa
que no alcanzó la franja, y el reset diario lo devuelve a `READY` para seguir
donde quedó.
