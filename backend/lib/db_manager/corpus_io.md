# Pasar el corpus a otra base

[← Volver al índice](../../../README.md#mapa-de-la-documentación)

El corpus lo recolecta una sola máquina; lo analiza el equipo entero. Cada
persona corre sus `run` de preprocesamiento y modelado sobre su propia base, así
que lo que hay que repartir son **los mensajes, no las conclusiones**.

La herramienta es `corpus_io`, y se invoca como módulo desde `backend/`:

```bash
python -m lib.db_manager.corpus_io exportar --snapshot 7
python -m lib.db_manager.corpus_io exportar --snapshot 8 --desde 7
python -m lib.db_manager.corpus_io importar corpus_ss7_20260923_225600.zip
python -m lib.db_manager.corpus_io verificar
```

## Qué viaja y qué no

| viaja | se queda |
|---|---|
| `config` | `run` |
| `social_media` | `message_versions` |
| `forum` | `preprocessing`, `preprocessing_pipeline` |
| `thread` | `model`, `model_instance` |
| `messages` | `evaluation` |
| `snapshot` | y el resto de las tablas de análisis |

Esa división no es arbitraria: es **quién escribe cada tabla**. El corpus lo
escribe una sola máquina, la que recolecta. El análisis lo escribe cada uno en su
base. De ahí sale todo lo demás.

`schedule` tampoco viaja, aunque no sea de análisis: los horarios de recolección
son de la máquina que recolecta.

## Del lado de quien recolecta

1. **Creá el snapshot** del corte que querés repartir. Desde el frontend, en la
   pestaña Snapshots.
2. **Exportá** con ese número de snapshot. El `.zip` cae en
   `backend/lib/db_manager/exports/`, que git ignora. Con `--salida` elegís otra
   ruta.
3. **Pasá el archivo** por donde pasás archivos: drive, pendrive, lo que sea. No
   va por el sistema — más abajo está el por qué.

Si es la segunda vez o más, agregá `--desde <snapshot anterior>` y el archivo
lleva sólo los mensajes nuevos.

Los exports hechos hasta octubre de 2026, uno por año del corpus:

| Snapshot | Modo | Mensajes en el archivo | Acumulado | Tamaño |
|---|---|---|---|---|
| 2019 | completo | 1.223.575 | 1.223.575 | 125 MB |
| 2020 | incremental | 1.629.717 | 2.853.292 | 162 MB |
| 2021 | incremental | 2.077.367 | 4.930.659 | 191 MB |
| 2022 | incremental | 1.960.263 | 6.890.922 | 180 MB |
| 2023 | incremental | 3.120.871 | 10.011.793 | 214 MB |
| 2024 | incremental | 2.933.812 | 12.945.605 | 232 MB |
| 2025 | incremental | 1.967.547 | 14.913.152 | 191 MB |

## Del lado de quien analiza

1. **Conseguí el `.zip`** por donde te lo hayan pasado. No hace falta que esté
   en ninguna carpeta especial: el comando lo lee de la ruta que le des.
2. **Poné tu base al día** con `alembic upgrade head`. Si tu esquema no coincide
   con el que generó el archivo, el import se niega de entrada — no entra a
   medias y después no se nota.
3. **Importá**: `python -m lib.db_manager.corpus_io importar <archivo>.zip`.
   Va tabla por tabla y avisa cuántas filas escribió en cada una.
4. **Al terminar corre `verificar` solo**, y te muestra cada snapshot con su
   conteo esperado y el presente. Si dice `ok`, tu copia tiene exactamente lo
   mismo que el origen para ese corte.

   **Si algún snapshot sale `INCOMPLETO`, no lo uses para un `run` todavía**: te
   va a devolver menos mensajes que en el origen, sin ningún error que lo avise.
   Volvé a correr el import del mismo archivo — es idempotente, así que no
   duplica nada — y si sigue sin cerrar, pedí el archivo de nuevo: puede haberse
   cortado en el camino.

Si te pasan más de un archivo (uno completo y después incrementales), importalos
**en orden**: cada incremental exige que el snapshot anterior ya esté completo
en tu base, y si no lo está el import se niega en vez de dejarte un hueco.

Podés correr `verificar` en cualquier momento, no sólo después de importar — es
de sólo lectura, así que sirve para chequear el estado de tu base antes de
arrancar un `run`.

## Por qué un import es inofensivo

Como el corpus tiene un único escritor, **sus ids son autoritativos**: `id_m =
84021` es la misma fila en todas las bases, y no hay nada que renumerar. Eso
habilita el contrato:

> El import es un **upsert por clave primaria**. Inserta lo nuevo, refresca los
> campos mutables de lo que ya está, y **no renumera, no borra, y no toca ninguna
> tabla de análisis.**

Por eso los `message_versions` y las asignaciones de tópicos de quien importa
siguen apuntando a los mismos mensajes después de importar: esos ids no se mueven.

## Por qué se ancla a un snapshot

No es sólo que un snapshot sea un corte reproducible: es que **trae su propio
conteo**.

El riesgo que importa no es el mensaje que falta, es el *snapshot* al que le falta
un mensaje. `max_id_m_ss` corta por orden de inserción, así que si del otro lado
falta una fila por debajo de ese corte, `mensajes_para_run` devuelve menos filas
que en el origen — mismo snapshot, datos distintos, **sin ningún error**. Ahí el
snapshot deja de significar lo mismo en las dos bases, que es lo único para lo que
existe.

No hizo falta inventar un checksum: `msg_qtty_ss` ya guardaba el conteo al
congelar. Contar las filas por debajo del corte y comparar es exacto. Eso es
`verificar`.

El conteo no queda fijo: cuando el recolector de YouTube borra mensajes por debajo
de un corte, `crud.borrar_mensajes` baja `msg_qtty_ss` en la misma transacción,
así el snapshot sigue cerrando en la base que recolecta. Del otro lado el snapshot
llega con el conteo nuevo mientras la copia todavía tiene esos mensajes:
`verificar` da `ok` porque compara presentes contra esperados con `>=`, y el
incremental tampoco se traba.

## Las guardas

- **Un incremental exige tener el tramo anterior.** El manifiesto dice desde qué
  corte arranca; si ese snapshot no está o no cierra, el import se niega en vez de
  dejar un hueco en el medio.
- **El manifiesto lleva la revisión de Alembic.** Importar contra otro esquema
  falla de entrada.
- **Las probabilidades de idioma viajan casteadas a `DOUBLE`.**
  `language_probability_m` es `FLOAT`: 24 bits de mantisa, que necesitan 9
  dígitos decimales para reconstruirse, y MySQL la renderiza con 6 en el
  protocolo de texto. Sin el cast, un `0.9000004529953003` llega como `0.9` y al
  reinsertarlo queda `0.8999999761581421` — por debajo del umbral. Medido: una
  fila de 1.223.575 cruzaba el umbral de 0.9 al copiarse, y la vista de Idioma
  filtra justamente por ahí.

## Lo que no hace, a propósito

- **Las bajas no se propagan.** Si se borra un foro del lado emisor, en las copias
  queda; lo mismo con los mensajes que borra el recolector de YouTube. Propagar
  bajas es lo que haría peligroso un import: un archivo mal armado borraría
  corpus ajeno. Si hace falta, se hace a mano y con una decisión atrás.
- **Los foros e hilos van completos, no cortados por el snapshot.** Un hilo creado
  después del corte viaja igual y se ve vacío hasta el próximo export. No afecta
  resultados: los `run` trabajan sobre `max_id_m_ss`, que no lo incluye. Sus
  marcas (`last_update_f`, `external_rev_t`) son contabilidad del recolector y no
  significan nada en una base que no recolecta.

## Por qué no hay un botón en el frontend

Porque no es un problema de interfaz, es un **trabajo asincrónico**. Las dos
operaciones son largas y mueven más de 100 MB, y el request/response
de HTTP es la forma equivocada para eso. Concretamente: la API no tiene volumen
de escritura donde dejar el zip, el timeout del frontend es de 180 segundos, y
bajar 125 MB por Streamlit los materializa dos veces en memoria. El archivo
además crece con cada año del corpus.

Un `.zip` se comparte por los medios que ya se usan para compartir archivos, y un
batch largo vive bien en una terminal.

Lo que **sí** tiene sentido llevar al frontend es `verificar`: "¿mi copia está
completa?" es una consulta, no una transferencia. Si algún día se quiere la
transferencia igual, el camino no es un endpoint sino encolarla como `run` —
el orquestador de procesamiento ya levanta trabajo de esa cola con estado y logs.
