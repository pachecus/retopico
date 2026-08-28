# orchestrators/scraping

El ciclo está entero: selección, lock, cierre, reset diario, parada y logs.
**Lo que es stub es el ejecutor** — todavía no hay scrapers portados, así que
`ejecutar()` loguea y espera cinco segundos. El resto funciona de verdad.

Dispara **por reloj**. Lee la tabla `schedule`, se fija cuáles jobs llegaron a su
hora y los ejecuta. No expone puerto ni recibe pedidos: el frontend cambia la
configuración a través de la API, que la escribe en la base, y este proceso la
lee en su próximo ciclo. Ninguno de los dos necesita que el otro esté vivo.

Va en un contenedor aparte del de procesamiento porque son dos animales
distintos: éste es un scheduler y el otro un consumidor de cola. Y porque una
corrida de modelo puede durar horas sin tener que arrastrar al scraper si se cae.

Importa `lib/db_manager` y, cuando existan, `lib/scrapers`.

## Selección de tareas

```sql
SELECT * FROM schedule
 WHERE enabled_s = TRUE
   AND status_s = 'READY'
   AND CURTIME() >= window_start_time_s
   AND (last_run_s IS NULL OR DATE(last_run_s) < CURDATE())
 ORDER BY window_start_time_s
 LIMIT 1
```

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

Dos límites que conviene tener presentes:

- **`MAX_EXECUTION_TIME` tiene un piso.** Un job con ventana anterior a
  `HORA_RESET` recién queda `READY` a esa hora. Si la franja ya venció para
  entonces, ese job no corre nunca y nada lo avisa. Tiene que ser mayor que
  *(hora de reset − ventana más temprana)*.
- **Las ventanas no cruzan medianoche.** `TIME` no da la vuelta al día, así que
  una ventana a las 23:00 sólo es elegible hasta las 23:59.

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
del scrape contra la del mensaje, que son dos relojes distintos. Un semáforo
calculado con reglas que no miden nada es peor que no tenerlo; números concretos
para comparar contra el reporte anterior sí dicen algo.

Tarda cerca de un minuto por el detalle por foro. Corre una sola vez, con el
sistema ya detenido, así que no molesta a nadie.

## Antes de implementarlo

- **Portar los scrapers, no reescribirlos.** `insertScrap_v2.py` (branch
  `add-youtube-db`) tiene lógica ganada a los golpes: rotación de API keys,
  reintentos de red, y semántica de "esto quedó incompleto" para no marcar como
  terminado lo que falló. Van a vivir en `lib/scrapers/`.
- **La tabla `schedule` todavía se queda corta.** Una red social ya puede tener
  varios schedules, pero `id_sm` sigue siendo `NOT NULL`: no entra nada que no
  esté atado a una red, como generar tópicos sobre todo el corpus.
