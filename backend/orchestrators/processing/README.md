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
| `id_mi IS NULL` | corrida de sólo preprocesamiento |
| `id_mi` con valor | corrida de modelo |

`id_ss` apunta al snapshot contra el que corre; en NULL, corre contra todo lo que
haya en la base. `params_r` lleva el resto de la configuración, incluido el rango
de fechas de mensajes a usar.

Los dos filtros son complementarios y conviene no confundirlos: el snapshot dice
**qué había cargado** (corta por orden de inserción), `params_r` dice **qué
ventana temporal usar** (corta por fecha del mensaje). Para preprocesamiento,
`crud.mensajes_para_run` ya aplica los dos junto con un tercer filtro
implícito: excluye lo que ese `id_pp` ya procesó, para que retomar un run
interrumpido no repita trabajo. Las claves que entiende dentro de `params_r`
son `fecha_inicio` / `fecha_fin` (ISO), ambas opcionales.

## Cómo se arma una corrida de preprocesamiento

Con `id_mi IS NULL`, lo que `ejecutar()` tiene que hacer —hoy stub, ver más
abajo— es:

```python
pipeline, pasos_db = crud.obtener_pipeline_con_pasos(session, run.id_pp)
pasos = from_db_steps(pasos_db)           # lib/preprocessing/pipeline.py

for lote in chunked(crud.mensajes_para_run(session, run).yield_per(1000), 1000):
    versiones = [(m.id_m, apply(m.message_m, pasos)) for m in lote]
    crud.guardar_versiones_mensajes(session, run.id_pp, versiones)
    session.commit()  # un commit por lote, no uno por mensaje ni uno solo al final
```

`apply()` no sabe nada de la base a propósito (ver
`lib/preprocessing/pipeline.py`); `crud` es lo único que la toca. El tamaño
de lote es una elección del ejecutor, no algo que `mensajes_para_run` fije.

## Evaluaciones

La tabla `evaluation` es una segunda cola: la API inserta `(id_r, id_em)` en
`READY` y este proceso la levanta. **Se atienden antes que los runs**: tardan
segundos y hay alguien esperando en la página de Tópicos; detrás de un run de
horas quedarían colgadas.

Por cada una, `_evaluation_cycle` carga con `crud` sólo lo que el método pide,
llama a `lib/evaluation` y guarda el resultado en `results_ev`. Si falla, cierra
en `ERROR` y el motivo queda en el log y en `results_ev.error`. Ver
`lib/evaluation/README.md`.

## Estados

Los mismos que en `schedule`, con la misma semántica de lock y de recuperación al
arrancar. La diferencia es que un `run` es de un solo uso: no vuelve a `READY` en
el reset diario, porque no es recurrente.

## Antes de implementarlo

- **`nlp_processor` no existe todavía.** Sus dependencias son pesadas
  (sentence-transformers, bertopic) y es parte de por qué este orquestador tiene
  imagen propia. Esto bloquea las corridas de *modelo* y el cálculo de
  embeddings — no bloquea la limpieza de texto, que ya tiene todo lo que
  necesita entre `lib/preprocessing` y `crud` (ver sección anterior).
- **La primera pasada no es un trabajo nocturno, es un backfill.** Hay 12,5M de
  mensajes y sólo 152.313 versiones limpias, todas del pipeline `legacy-preclean`
  anterior al versionado. Ningún embedding está calculado. `mensajes_para_run`
  excluye lo ya procesado por el `id_pp` del run, así que un backfill que se
  corta a la mitad se puede volver a encolar sin reprocesar esos 152.313.
- **Las listas de palabras siguen fuera de la base.** `params_p` guarda la
  referencia al diccionario, no el diccionario. Si apunta a un archivo que cambia
  sin dejar rastro, dos corridas con el mismo `id_pp` dejan de ser comparables y
  nada en la base lo indica.

## Changelog

### Traducción de la API de `lib/preprocessing` al inglés

Los nombres de función de la librería de preprocesamiento estaban en
español. Se tradujeron al inglés para alinearlos con el resto de la base de
código (el ORM ya usa nombres en inglés: `Preprocessing`, `PipelineSequence`,
etc.) y evitar mezclar los dos idiomas en la firma pública de un mismo
módulo. Los comentarios y docstrings se mantuvieron en español; sólo
cambiaron identificadores de código (funciones, parámetros y variables).

Este orquestador es el único consumidor de `lib/preprocessing` fuera de la
propia librería, así que el cambio se reflejó acá también:

| Antes (`lib/preprocessing`) | Ahora |
|---|---|
| `aplicar(texto, pasos)` | `apply(text, steps)` |
| `desde_pasos_db(pasos_db)` | `from_db_steps(db_steps)` |
| `disponibles()` | `available()` |
| `obtener(clave)` | `get(key)` |

En `main.py` se actualizaron el import (`from lib.preprocessing import
apply, from_db_steps`) y las dos llamadas dentro de
`_ejecutar_preprocesamiento`. No cambió ninguna lógica ni el contrato con la
base: las claves que vive dentro de `params_p` (`modulo`, `archivo`,
`libreria`, `idioma`, etc.) siguen siendo las mismas, así que ningún dato ya
cargado en el catálogo (tabla `preprocessing`) necesita migrarse.

Las claves de registro de cada paso (`"identity"`, `"clean_noise"`,
`"delete_stopwords"`, `"normalize_orthography"`, `"dictionary_filter"`) no
cambiaron: ya estaban en inglés y son las que `params_p['modulo']` debe
seguir referenciando. El detalle completo de la traducción interna de la
librería (nombres de funciones auxiliares, variables locales, etc.) está en
el README de `lib/preprocessing`.

### Alta de los pasos en el catálogo

Los cinco pasos que ya existen en código (`identity`, `clean_noise`,
`delete_stopwords`, `normalize_orthography`, `dictionary_filter`) todavía no
tienen fila propia en la tabla `preprocessing`. El README de
`lib/preprocessing` incluye los `INSERT` necesarios para darlos de alta,
listos para correr contra la base antes de encolar la primera corrida de
preprocesamiento versionado.