# lib/collectors/youtube

[← Volver al índice](../../../../README.md#mapa-de-la-documentación)

El foro es el **canal**, el hilo el **video** y los mensajes los **comentarios**
con sus respuestas. Los canales se leen de `forum`: `external_id_f` es el handle
con el que se consulta la API —también acepta el id del canal— y `name_f` el
título que la API devuelve. Agregar un canal es insertar una fila, no tocar
código.

**Usa `recorrer()`, con un paso antes.** Le pasa a `correr()` su propio
recorrido, `recorrer_con_refresco`: primero relee los videos vencidos y después
llama a `recorrer()` con la cuota que sobre.

## La cuota manda

Se habla con la Data API de YouTube, que cobra en unidades y tiene un límite
diario **por proyecto de Google Cloud**. Es la única red donde quedarse sin
presupuesto es lo esperable casi todos los días.

La key se lee de `YT_API_KEY_1`. El cliente lleva
la cuenta de lo que gasta, hasta `CUOTA_POR_KEY` unidades. El código admite
además `YT_API_KEY_2`, `YT_API_KEY_3`, … y rota de una a otra al agotarse la
cuota, pero ese mecanismo no se usa.

| Pedido | Cuesta |
|---|---|
| Resolver un canal | 1 unidad |
| Una página del catálogo, 50 videos | 1 unidad |
| El conteo de comentarios de esos 50 videos | 1 unidad |
| Una página de comentarios, 100 hilos | 1 unidad |
| Una página de respuestas de un hilo, 100 | 1 unidad |

Cuando se agota la cuota, la corrida sale por
`RecolectorInterrumpido` y el job cierra en `INTERRUPTED`, que el reset diario
devuelve a `READY` sin que nadie lo toque. Al día siguiente sigue donde quedó.

El contador propio arranca en cero cada corrida, pero el de Google es acumulado
por día: la cuota se puede agotar antes de que el contador del cliente llegue al
límite. Cuando Google la da por agotada, la corrida se corta igual que con el
contador.

## Cada corrida: primero el refresco

Un video se vuelve a leer entero a los `DIAS_REFRESCO` (25) días de su última
lectura completa, aunque su conteo no se haya movido. Antes de recorrer los
catálogos, la corrida toma los videos con la marca vencida o sin marca, del más
viejo al más nuevo, y los relee uno por uno.

- **Va por id de video**, sin pasar por el catálogo. Entran también los videos de
  canales que ya no se resuelven o no tienen identificador.
- **Sólo los que tienen mensajes guardados.** Uno vacío no tiene nada que
  refrescar; si recibe comentarios, lo trae la caminata.
- **Conserva la revisión guardada.** Así la caminata de después no vuelve a abrir
  un video recién refrescado si su conteo no cambió.
- **El orden es la prioridad de la cuota.** Mientras quede algo vencido, la
  corrida se va en releerlo; la caminata recibe lo que sobre.

El resumen de la corrida suma `hilos_refrescados`, `hilos_por_refrescar` (marca
de más de 25 días o sin marca) e `hilos_vencidos` (más de `DIAS_VENCIDO`, 30).

Después de mover la ventana, todas las marcas quedan anteriores a
`ventana_cambiada_en` y la caminata reabre cada video. Esa primera pasada hace
el trabajo del refresco para todo el corpus: al terminar, cada video tiene una
marca nueva y el refresco vuelve a repartirse a los 25 días.

## La revisión: el conteo de comentarios

Sale junto con el catálogo: se pide la página de 50 videos y enseguida el conteo
de esos mismos 50. Si el conteo no se movió, el video se saltea sin abrirlo,
salvo que le toque el refresco.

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

Sólo dos errores son un final: el video ya no existe (`videoNotFound`) o tiene
los comentarios desactivados (`commentsDisabled`). En los dos, lo que YouTube
muestra es nada, y el video se lee como vacío. Cualquier otro error —un 403 sin
ese motivo, una key que dejó de servir, una falla al traer las respuestas de un
hilo— deja el video incompleto con lo que se haya traído. El motivo se lee del
cuerpo JSON de la respuesta, no del texto del error.

## La base queda igual a lo que devuelve YouTube

Cada lectura completa, del refresco o de la caminata, coteja todo lo guardado
del video en los años ya recolectados: desde `anio_inicio_corpus` hasta el fin
del año más alto entre la ventana y el mensaje más nuevo de YouTube. No depende
de dónde esté la ventana.

El emparejamiento es por texto y fecha, por cantidad, como en las demás redes
(ver [`lib/collectors`](../README.md)):

| En YouTube | En la base |
|---|---|
| Sigue igual | Conserva su `id_m` |
| Es nuevo | Se inserta |
| Ya no está | Se borra, con sus `message_versions` y `message_dt` |
| Fue editado | Se borra el viejo y entra el nuevo, con otro `id_m` |

Entre copias iguales se borran las de `id_m` más alto. Cada snapshot cuyo corte
incluía un mensaje borrado baja su `msg_qtty_ss`, así `verificar` sigue
cerrando; el snapshot conserva su corte, pero ya no tiene lo mismo que cuando se
creó.

Una lectura incompleta nunca borra: que un comentario no haya venido no quiere
decir que no exista. Guarda lo nuevo que trajo y deja el video sin marca, para
el próximo intento.

### El freno

Si una lectura completa borraría **más de 20 mensajes y más de la mitad** de lo
guardado del video, no se escribe nada, ni siquiera lo nuevo. El video queda sin
marca, se reintenta en cada corrida y el log registra `hilo_frenado` con su
`id_t`, cuántos tenía (`guardados`) y cuántos se borrarían (`a_borrar`). Una
lectura que vuelve casi vacía es más probable que sea una falla que un borrado
real.

El video inexistente y los comentarios desactivados no pasan por el freno.

### Revisar un video frenado

```bash
docker compose run --rm collection_orchestrator python -m lib.collectors.youtube.revisar <id_t>
```

Relee el video, muestra cuánto insertaría y borraría, con una muestra de los
textos a borrar, y pregunta antes de aplicar. Lo que muestra es la
reconciliación hecha de verdad en una transacción que se deshace si no se
confirma. Para decidir, alcanza con abrir el video en el navegador: si los
comentarios ya no están, se aplica; si siguen, fue una falla y el video se
reintenta solo. Gasta cuota como cualquier lectura.

## Los errores de red

Los errores transitorios —timeout, SSL, conexión reseteada— reintentan el mismo
pedido con pausa creciente, en vez de tirar abajo una corrida de horas. Van
aparte de los de cuota.

Cada pedido tiene timeout de socket. Sin él, una conexión que se cuelga deja el
proceso esperando para siempre.
