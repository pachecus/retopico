# orchestrators/scraping

El ciclo está entero: selección, lock, cierre, cooldown, recuperación y logs.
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

`FINISHED` e `INTERRUPTED` vuelven solos a `READY` cuando se cumple su cooldown
—constantes del módulo, no columnas de la base—, y el de `INTERRUPTED` es más
largo. **`ERROR` es terminal**: queda así hasta que alguien lo reactive desde el
frontend.

Al arrancar, el proceso pasa a `INTERRUPTED` cualquier fila que encuentre en
`RUNNING`. Con un solo worker por contenedor eso es correcto por construcción: si
el proceso recién arranca, no hay nadie ejecutando nada, así que cualquier
`RUNNING` es basura de una corrida que murió sin avisar. Sin esto, esa fila
quedaría trabada para siempre.

**Toda interrupción consume el intento del día.** Sea por timeout o porque el
proceso murió, se sella `last_run_s`, así que el job no vuelve a correr hasta su
próxima ventana. Es lo que evita que un contenedor en loop de reinicio dispare el
mismo scraper una y otra vez.

El cooldown tiene que ser **menor a 24 horas**: si fuera más largo, el job
llegaría a su próxima ventana todavía en `FINISHED` y se saltearía un día entero.

## Antes de implementarlo

- **Portar los scrapers, no reescribirlos.** `insertScrap_v2.py` (branch
  `add-youtube-db`) tiene lógica ganada a los golpes: rotación de API keys,
  reintentos de red, y semántica de "esto quedó incompleto" para no marcar como
  terminado lo que falló. Van a vivir en `lib/scrapers/`.
- **La tabla `schedule` todavía se queda corta.** Una red social ya puede tener
  varios schedules, pero `id_sm` sigue siendo `NOT NULL`: no entra nada que no
  esté atado a una red, como generar tópicos sobre todo el corpus.
