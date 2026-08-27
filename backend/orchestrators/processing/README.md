# orchestrators/processing

El ciclo está entero: cola, lock, cierre, recuperación y logs. **Lo que es stub
es el ejecutor** — `lib/nlp_processor` no existe todavía, así que `ejecutar()`
loguea qué tendría que hacer y espera cinco segundos. El resto funciona de
verdad.

Dispara **por demanda**. La tabla `run` es su cola de trabajo: la API inserta una
fila en `READY` cuando el usuario encola una corrida desde el frontend, y este
proceso levanta la primera que encuentre. No expone puerto ni recibe pedidos.

Se encarga de tres cosas: preprocesamiento, modelos de tópicos y evaluación.
Importa `lib/db_manager` y, cuando exista, `lib/nlp_processor`.

## Selección de tareas

```sql
SELECT * FROM run WHERE status_r = 'READY' ORDER BY id_r LIMIT 1
```

Un solo worker por contenedor, así que tomar la tarea es un `UPDATE` a `RUNNING`
y listo. Si algún día corren varios en paralelo, esto necesita un heartbeat.

## Qué corre cada run

No hay columna de tipo: **el tipo es implícito**.

| | |
|---|---|
| `id_mdl IS NULL` | corrida de sólo preprocesamiento |
| `id_mdl` con valor | corrida de modelo |

`id_ss` apunta al snapshot contra el que corre; en NULL, corre contra todo lo que
haya en la base. `params_r` lleva el resto de la configuración, incluido el rango
de fechas de mensajes a usar.

Los dos filtros son complementarios y conviene no confundirlos: el snapshot dice
**qué había cargado** (corta por orden de inserción), `params_r` dice **qué
ventana temporal usar** (corta por fecha del mensaje).

## Estados

Los mismos que en `schedule`, con la misma semántica de lock y de recuperación al
arrancar. La diferencia es que un `run` es de un solo uso: no vuelve a `READY` en
el reset diario, porque no es recurrente.

## Antes de implementarlo

- **`nlp_processor` no existe todavía.** Sus dependencias son pesadas
  (sentence-transformers, bertopic) y es parte de por qué este orquestador tiene
  imagen propia.
- **La primera pasada no es un trabajo nocturno, es un backfill.** Hay 12,5M de
  mensajes y sólo 152.313 versiones limpias, todas del pipeline `legacy-preclean`
  anterior al versionado. Ningún embedding está calculado.
- **Las listas de palabras siguen fuera de la base.** `params_p` guarda la
  referencia al diccionario, no el diccionario. Si apunta a un archivo que cambia
  sin dejar rastro, dos corridas con el mismo `id_pp` dejan de ser comparables y
  nada en la base lo indica.
