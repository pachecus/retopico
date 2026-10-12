# orchestrators/scraping

[← Volver al índice](../../../README.md#mapa-de-la-documentación)

El ciclo está entero: selección, lock, plazo, cierre, reset diario, parada y
logs. El ejecutor despacha a [`lib/scrapers`](../../lib/scrapers/README.md) según la red social del job.
**Están portados los siete: YouTube, GameOver Uruguay, Reddit,
UruguayMilitaria, Montevideo Portal, ForoBolso y X.**

Dispara **por reloj**. Lee la tabla `schedule`, se fija cuáles jobs llegaron a su
hora y los ejecuta. No expone puerto ni recibe pedidos: el frontend cambia la
configuración a través de la API, que la escribe en la base, y este proceso la
lee en su próximo ciclo. Ninguno de los dos necesita que el otro esté vivo.

Va en un contenedor aparte del de procesamiento porque son dos animales
distintos: éste es un scheduler y el otro un consumidor de cola. Y porque una
corrida de modelo puede durar horas sin tener que arrastrar al scraper si se cae.

Importa [`lib/db_manager`](../../lib/db_manager/README.md) y `lib/scrapers`.

## Qué se recolecta

Una **ventana de un año**, la misma para las siete redes, guardada en la tabla
`config`. Se recolecta 2019 entero, se congela un snapshot, se pasa a 2020, y
así hasta el presente.

Lo que define si un mensaje entra es **su propia fecha**, no la del video o el
hilo que lo contiene: un comentario de 2019 sobre un video de 2015 entra igual.
El borde es medianoche uruguaya, guardado en UTC — `date_m >= AAAA-01-01 03:00`.

Se eligió una ventana y no un piso abierto porque **un año pasado cierra de
verdad**: nada nuevo puede fecharse en 2019, así que "2019 está completo" es una
afirmación permanente, y el snapshot que se saca encima cubre un período entero
en vez de un corte arbitrario.

De ahí salen dos reglas que conviene tener presentes:

- **El catálogo se puede podar hacia adelante, nunca hacia atrás.** Un mensaje no
  puede ser anterior a su hilo, así que para 2019 no hace falta abrir nada
  publicado después. Pero un video de 2015 sí se abre, porque puede tener
  comentarios de 2019.
- **Mover la ventana invalida todas las marcas de completitud.** Es lo que hace
  `ventana_cambiada_en`: sin eso, cada hilo se saltearía porque su señal no
  cambió, y el año nuevo no se recolectaría nunca. Por eso el año y esa marca se
  escriben en la misma operación y no por separado.

El año está cubierto cuando ningún foro queda pendiente. Ese es el momento de
congelar y avanzar, y el frontend lo muestra.

### Retirar una red

`social_media.enabled_sm` en False es una red de la que **se dejó de
recolectar**. Sus mensajes siguen siendo corpus y se consultan igual; lo que
cambia son dos cosas, y la segunda es la que la hace necesaria:

- El orquestador no levanta sus jobs. `proximo_schedule` filtra por la red antes
  que por el schedule: son dos decisiones de distinto nivel, y "esta red no se
  recolecta más" no puede quedar colgando de que alguien se acuerde de pausar
  todos sus jobs uno por uno.
- Sus foros salen de la cuenta de cobertura. Si no, quedarían `pendientes` para
  siempre —nadie los va a completar— y la señal de "el año cerró" no se
  encendería nunca: el avance de año queda trabado en el frontend. Es el mismo
  motivo por el que los foros sin identificador ya estaban afuera.

Retirar **no toca los schedules ni los foros**. Al reactivar, los jobs quedan
como estaban, así que hay que volver a habilitarlos a mano — pausarlos
automáticamente sería una escritura que después nadie deshace.

No es `external_id_f = NULL` en cada foro, que sacaría los foros de la cuenta
igual: eso se lee como "mal configurado", la pantalla de Foros ofrece un campo
para corregirlo, y alguien lo corregiría. Retirar una red es una decisión y tiene
que poder leerse como tal.

### La salida de emergencia

El avance de a un año es el camino normal, y sigue siendo el único que la API
acepta sin que se lo pidan explícito. Pero hay casos que de a un año no se
resuelven: agregar un foro en 2022 que no existía cuando se recolectó 2020, o
querer bajar el piso a un año anterior al que arrancó el corpus. Para eso,
`PUT /scraping/config/anio` acepta `forzar`, que deja saltar la guarda a pedido
en vez de sacarla.

Tres cosas que conviene tener claras antes de usarlo:

- **Volver a un año no sobrescribe nada.** El scraper relee el hilo entero cada
  vez y `insertar_mensajes` compara contra lo guardado para insertar sólo la
  diferencia, así que un año ya bajado no se duplica ni se pisa. Los `id_m`
  viejos quedan donde están, que es lo que sostiene la FK de `message_versions`,
  las asignaciones de tópicos y los cortes de los snapshots.
- **Lo que cuesta es cuota.** Invalidar las marcas apaga la señal de cambio
  —`al_dia` exige que la marca sea posterior a `ventana_cambiada_en`—, así que
  el catálogo se reabre entero. Es deliberado, es lo que hace que un año nuevo
  se recolecte de verdad, y volver para atrás paga exactamente lo mismo.
- **La ventana es una sola para las siete redes.** Volver a 2020 hace que
  *todos* los scrapers re-recorran sus foros de 2020, aunque lo que interese sea
  uno solo. No hay backfill por foro: mientras tanto, lo práctico es pausar los
  schedules de las otras redes y volver a habilitarlos después.

Saltar hacia adelante es el movimiento que no tiene vuelta: los años salteados
quedan sin recolectar y nada lo avisa después. Lo único visible es que tienen
menos mensajes de los que deberían.

## Selección de tareas

```sql
SELECT s.* FROM schedule s
  JOIN social_media sm ON sm.id_sm = s.id_sm
 WHERE sm.enabled_sm = TRUE
   AND s.enabled_s = TRUE
   AND s.status_s = 'READY'
   AND CURTIME() >= s.window_start_time_s
   AND CURTIME() <  ADDTIME(s.window_start_time_s, '02:00:00')
 ORDER BY s.window_start_time_s
 LIMIT 1
```

Las dos horas del límite superior son `MAX_EXECUTION_TIME`: es la franja, que se
explica más abajo. El `JOIN` deja afuera los jobs de una red retirada.

`status_s` es NOT NULL justamente por esto: una fila en NULL quedaría afuera de
la comparación para siempre, y sería un job invisible que nunca corre sin que
nada lo delate.

## Estados

```
READY ──> RUNNING ──┬──> FINISHED     terminó bien
                    ├──> INTERRUPTED  timeout, o el proceso murió
                    └──> ERROR        error no controlado
```

`RUNNING` además de informar funciona como **lock**: sin él, un scrape de seis
horas se volvería a disparar en cada ciclo.

## El día

A `HORA_RESET` —las 00:30— todo lo que quedó en `FINISHED` o `INTERRUPTED` vuelve
a `READY`. **`ERROR` queda afuera del reset a propósito**: es lo que persiste una
parada hasta que alguien la levante.

```
00:30   reset     FINISHED e INTERRUPTED vuelven a READY
03:00   abre      llega a su ventana y está READY
03:40   cierra    FINISHED, y ahí se queda
05:00   vence     ventana + MAX_EXECUTION_TIME. Si no arrancó, hoy ya no arranca
00:30   reset     empieza el día siguiente
```

No hace falta una guarda diaria aparte: con un reset por día, el propio estado
alcanza para que un job no se dispare dos veces.

## La franja

Cada job va desde su ventana hasta esa hora más `MAX_EXECUTION_TIME`. Pasada la
franja no arranca, así que reactivar después de una parada retoma sólo lo que
todavía tiene sentido correr en vez de relanzar el día entero.

Dos límites, que **ya no dependen de que alguien se acuerde**: los valida
`crud.validar_ventana` y la API rechaza el alta o la edición que los rompa.

- **Las ventanas no cruzan medianoche.** `ADDTIME` no da la vuelta al día: una
  ventana a las 23:30 con franja de dos horas da el límite `25:30:00`, que
  MariaDB acepta —`TIME` llega a 838:59:59— y que `CURTIME()` no alcanza nunca.
  El job queda elegible sólo hasta las 23:59:59, así que arranca con los minutos
  que le queden al día en vez de su franja entera. Sin error y sin log. La hora
  más tardía posible es *(medianoche − `MAX_EXECUTION_TIME`)*: hoy, las 22:00.
- **`MAX_EXECUTION_TIME` tiene un piso.** Un job con ventana anterior a
  `HORA_RESET` recién queda `READY` a esa hora. Si la franja ya venció para
  entonces, ese job no corre nunca y nada lo avisa. Tiene que ser mayor que
  *(hora de reset − ventana más temprana)*. Con los valores de hoy —00:30 y dos
  horas— no se puede dar; la validación lo cubre igual, para que mover el reset
  no reabra el agujero en silencio.

Las dos constantes viven en `lib/db_manager/crud.py`, al lado de
`proximo_schedule`, y no acá: la API las necesita para validar y no puede
importar un orquestador. Se siguen pasando explícitas en cada llamada.

## La parada

Un `RUNNING` al arrancar significa que el contenedor murió a mitad de una
corrida. Con un solo worker eso es inequívoco: si el proceso recién arranca, no
hay nadie ejecutando nada.

Ante eso **se detiene todo**, no sólo el job que se colgó: un scrape cortado pudo
dejar `last_update_f` o `last_update_t` adelantadas sin haber escrito los
mensajes, y eso no se detecta después. Todos los schedules pasan a `ERROR`, se
escribe un reporte de salud en `logs/salud/` y el proceso queda vivo sin tomar
trabajo.

No termina el proceso a propósito: con `restart: unless-stopped`, Docker lo
levantaría, encontraría el mismo estado y volvería a parar — un loop de
reinicios. Se queda mirando hasta que no quede ningún schedule en `ERROR`, que es
lo que hace el botón **Reactivar todos** del frontend.

Un `ERROR` común —un job que falló por su cuenta— frena sólo a ese job y se
reactiva con el botón individual.

## El reporte de salud

Es una **foto del estado**, no un veredicto: conteos por tabla, el último mensaje
de cada foro, y un único chequeo con resultado (foros sin threads, que por
dominio no puede pasar).

Probamos cuatro chequeos contra datos reales y tres daban falsas alarmas — la
marca de agua adelantada marcaba el 89% de los threads porque compara la fecha
del scrape contra la del mensaje, que son dos relojes distintos (medido en
agosto de 2026). Un semáforo
calculado con reglas que no miden nada es peor que no tenerlo; números concretos
para comparar contra el reporte anterior sí dicen algo.

Tarda cerca de un minuto por el detalle por foro. Corre una sola vez, con el
sistema ya detenido, así que no molesta a nadie.

## El ejecutor

`ejecutar()` busca el scraper en el registro de `lib/scrapers` por el `name_sm`
de la red del job y lo llama con `(session, id_sm, log, plazo)`. **Una red sin
scraper lanza**, no pasa de largo: el job cierra en `ERROR` y se ve, en vez de
darse por terminado sin haber corrido.

Va por la red y no por `service_s` a propósito. Ese campo se escribe a mano en
el frontend, así que un schedule puede llamarse como quiera —`yt nocturno`,
`youtube-catchup`— y sigue despachando bien. Y sobre todo, no puede discrepar
de `id_sm`: si decidiera el despacho, un schedule con la red de YouTube y el
nombre de otra correría el scraper equivocado sobre los foros de YouTube, no
resolvería ninguno y cerraría en `FINISHED` sin haber hecho nada.

El scraper commitea sus propios lotes sobre la sesión del ciclo. Cómo sale
decide el estado:

| Cómo termina | Cierra en |
|---|---|
| Vuelve sin excepción | `FINISHED` |
| `ScraperInterrumpido` — cuota agotada, franja vencida | `INTERRUPTED` |
| Cualquier otra excepción | `ERROR` |

**`INTERRUPTED` es el caso que hace que esto funcione día a día.** Quedarse sin
cuota es lo esperable, no una falla, y ese estado vuelve solo a `READY` en el
reset de las 00:30. Con `ERROR` habría que reactivar a mano todas las mañanas.

Antes de cerrar el job se hace `rollback()`. Si el scraper murió con la
transacción rota, el `UPDATE` del cierre fallaría también y el schedule quedaría
en `RUNNING` — que al arrancar de nuevo se lee como corrida colgada y dispara la
parada total, por una causa que no es.

## El plazo

`window_start_time_s + MAX_EXECUTION_TIME` de hoy. Se le pasa al scraper, que lo
chequea **entre hilos** y corta limpio: un corte a mitad de un commit dejaría la
marca de agua sin sus mensajes, que es justo lo que motiva la parada total.

Las fuentes que paginan mucho pueden consultarlo también entre páginas, pero
devolviendo lo que llevan en vez de lanzar. Un video grande son miles de
páginas y perderlas sería tirar horas de trabajo.

De acá sale la única regla al configurar schedules: **van separados por al menos
dos horas**. Hay un solo worker, así que dos en la misma ventana no pueden
correr a la vez y el segundo perdería parte de su franja. No se bloquea, pero se
avisa: `crud.solapamientos` detecta los pares que quedaron demasiado juntos y la
página de Scraping los muestra.

## El idioma

Cada mensaje se clasifica al insertarse. `lib/scrapers/lang_detect.py` detecta
el idioma con `py3langid` y lo guarda junto con el mensaje, en `language_m` y
`language_probability_m`. Si el clasificador no está instalado o no resuelve,
los dos campos quedan en NULL y la corrida sigue: el idioma es metadata
secundaria y un scrape no se cae por eso.

`backfill_idioma.py`, en esta carpeta, es un script de una sola vez para los
mensajes anteriores a esa detección. Es idempotente y reanudable:

```bash
docker compose exec scraping_orchestrator python backfill_idioma.py
```

## Portar los scrapers, no reescribirlos

El código original vive en la branch `experimentation`, bajo `Exp/Scrappers/`, y
tiene lógica ganada a los golpes: rotación de API keys entre proyectos, timeout
de socket, reintentos de red separados de los de cuota. Al portar cada uno hay
dos cosas que sí cambian:

- **Sacarle la orquestación.** Los de `experimentation` consultaban `schedule`
  ellos mismos, con su propia ventana horaria. Eso ahora es de acá.
- **Revisar la atomicidad de la marca de agua.** Tienen que avanzar en la misma
  transacción que los mensajes del lote. Los de YouTube y GameOver la
  adelantaban sin mirar si un hilo había quedado a medias, y eso pierde datos en
  silencio.

## Lo que la tabla `schedule` todavía no cubre

Una red social ya puede tener varios schedules, pero `id_sm` sigue siendo
`NOT NULL`: no entra nada que no esté atado a una red, como generar tópicos
sobre todo el corpus.
