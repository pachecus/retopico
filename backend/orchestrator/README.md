# orchestrator

**Esqueleto.** El contenedor levanta y se mantiene vivo, pero todavía no
dispara ninguna tarea: `orchestrator.py` solo se conecta a la base y espera.
Sirve para tener el cableado verificado de antemano.

Corre por su cuenta, en su propio contenedor, según los horarios de la tabla
`schedule`. No expone puerto ni recibe pedidos: el frontend cambia la
configuración a través de la API, que la escribe en la base, y el orquestador
la lee en su próximo ciclo. Ninguno de los dos necesita que el otro esté vivo.

Va en un contenedor aparte porque una corrida puede durar horas, y no tiene que
caerse si se reinicia la API.

Importa `lib/db_manager` y, a futuro, `lib/nlp_processor` para disparar la
generación de tópicos automatizada.

## Antes de implementarlo

- **Portar los scrapers, no reescribirlos.** `insertScrap_v2.py` (branch
  `add-youtube-db`) tiene lógica ganada a los golpes: rotación de API keys,
  reintentos de red, y semántica de "esto quedó incompleto" para no marcar como
  terminado lo que falló.
- **La tabla `schedule` se queda corta.** Hoy `id_sm` es `NOT NULL` y `UNIQUE`,
  o sea: una red social = un solo schedule, y ningún schedule sin red social.
  Eso deja afuera tareas que no son por red (generación de tópicos sobre todo
  el corpus) y horarios múltiples para una misma red.
