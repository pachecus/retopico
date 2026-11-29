# db_manager

[← Volver al índice](../../../README.md#mapa-de-la-documentación)

Único punto de acceso a la base MariaDB. Vive en `backend/lib/`: la API y los dos
orquestadores lo importan como **librería Python** en su propio proceso — no es
un servicio con puerto propio, y nadie más se conecta a la base por su cuenta.

**Hay una sola base.** Un corpus reproducible ya no es una segunda base con una
copia entera, sino un corte lógico sobre ésta: la tabla `snapshot` guarda un
`max_id_m_ss` y las corridas filtran por él. Ver `crud.crear_snapshot()`.

| Archivo | Qué es |
|---|---|
| `models.py` | Modelos SQLAlchemy. **Fuente de verdad del esquema.** |
| `database.py` | Engine y sesiones. Todo lo demás importa la conexión desde acá. |
| `crud/` | Funciones de lectura/escritura sobre una `session` ya abierta, un módulo por tabla o por tema. |
| `menu.py` | Menú interactivo para explorar la base (foros, threads, mensajes, consola SQL). |
| `backup.py` | Backups: generar, restaurar, listar y borrar. |
| `corpus_io.py` | Pasa el corpus a otra base: exporta e importa un `.zip` anclado a un snapshot. |
| `alembic/` | Migraciones versionadas del esquema. |

## Puesta en marcha

Está en el [README de la raíz](../../../README.md).

## El esquema

Las tablas y cómo se relacionan. La fuente de verdad es `models.py`; el
diagrama muestra sólo las relaciones, sin columnas.

```mermaid
erDiagram
    social_media ||--o{ forum : tiene
    social_media ||--o{ schedule : "se recolecta con"
    forum ||--o{ thread : contiene
    thread ||--o{ messages : contiene
    preprocessing ||--o{ pipeline_sequence : "es paso en"
    preprocessing_pipeline ||--o{ pipeline_sequence : ordena
    messages ||--o{ message_versions : "se limpia en"
    preprocessing_pipeline ||--o{ message_versions : produce
    model ||--o{ model_instance : "se configura en"
    preprocessing_pipeline ||--o{ run : "limpia para"
    model_instance |o--o{ run : "corre en"
    snapshot |o--o{ run : acota
    user |o--o{ run : encola
    run ||--o{ dynamic_topics : genera
    dynamic_topics ||--o{ message_dt : agrupa
    messages ||--o{ message_dt : "se asigna en"
    dynamic_topics ||--o{ thread_dt : agrupa
    thread ||--o{ thread_dt : "se asigna en"
    run ||--o{ evaluation : "se mide en"
    evaluation_method ||--o{ evaluation : aplica
    config
    imported_run
```

Se lee en tres grupos:

- **El corpus**: `social_media`, `forum`, `thread` y `messages`, más `schedule`
  (los jobs que lo recolectan), `config` (la ventana de recolección) y `snapshot`
  (los cortes reproducibles). Lo escribe una sola máquina.
- **El preprocesamiento**: `preprocessing` es el catálogo de pasos,
  `preprocessing_pipeline` los encadena por medio de `pipeline_sequence`, y
  `message_versions` guarda el texto limpio de cada mensaje por pipeline.
- **El análisis**: `model` y `model_instance` son el catálogo de algoritmos y
  sus configuraciones; `run` es cada tarea encolada; `dynamic_topics`,
  `message_dt` y `thread_dt` son su resultado; `evaluation` y
  `evaluation_method`, sus métricas.

`config` e `imported_run` no tienen claves foráneas. La segunda guarda la ficha
de un run de otra base, y no depende de tener su pipeline ni sus mensajes.

En un `run`, el pipeline es obligatorio; la instancia de modelo, el snapshot y
el autor son opcionales.

## Los módulos de `crud/`

`crud` es un paquete con un módulo por tabla o por tema. Desde afuera se usa igual
que siempre, `crud.<función>`: `crud/__init__.py` re-exporta todos los nombres.

| Módulo | Qué cubre |
|---|---|
| `corpus.py` | Las primitivas de `corpus_io`: upsert por clave primaria, lectura paginada de mensajes y verificación de snapshots. |
| `redes.py`, `foros.py`, `hilos.py` | El catálogo del corpus: redes, foros e hilos, con su cobertura y sus marcas de agua. |
| `mensajes_lectura.py` | Búsqueda, filtros, conteo, muestreo y exportación de mensajes. |
| `mensajes_estadisticas.py` | Estadísticas de mensajes por año, red, foro, idioma y confianza. |
| `mensajes_escritura.py` | La inserción de mensajes desde los recolectores, la reconciliación y el borrado. |
| `alcance.py` | `AlcanceDeRun`: los filtros que deciden qué mensajes entran en un run (snapshot, fechas, idiomas, confianza y foros). |
| `versiones.py` | Los textos preprocesados de cada pipeline, y qué mensajes le corresponden a un run. |
| `resultados.py` | El guardado del resultado de un modelo: tópicos y asignaciones. |
| `config.py` | La ventana anual de recolección. |
| `snapshots.py` | Los cortes reproducibles del corpus. |
| `preprocesamiento.py`, `pipelines.py` | El catálogo de pasos y los pipelines que los encadenan. |
| `schedules.py` | Los jobs de recolección: selección, lock, cierre, reset y parada. |
| `usuarios.py` | El autor de los runs. |
| `modelos.py`, `instancias.py` | El catálogo de algoritmos y sus instancias con parámetros. |
| `runs.py` | La cola de procesamiento. |
| `topicos.py` | Los tópicos de un run, para evaluarlo y para mostrarlo. |
| `evaluaciones.py` | El catálogo de métodos de evaluación y su cola. |
| `fichas.py` | Las fichas de runs que se exportan e importan entre bases. |
| `resumenes.py` | Resúmenes que cruzan varias tablas, como el reporte de salud. |

Un módulo sólo importa de otro en un sentido (no hay ciclos): `foros` e `hilos` usan
`config`; `alcance`, `versiones` y `mensajes_estadisticas` usan `mensajes_lectura`; `versiones` usa `alcance`; `runs` usa
`evaluaciones` y `usuarios`; `fichas` usa `runs`, `evaluaciones`, `pipelines`,
`usuarios` y `versiones`; `resumenes` usa `mensajes_escritura`.

Los estados (`READY`, `FINISHED`...) y las claves de `params_r` no se escriben como texto: salen de
[`lib/dominio`](../dominio/README.md).

El alcance de un run se lee en un solo lugar, `AlcanceDeRun`. El orquestador local lo aplica a su
consulta (`aplicar`) y la API lo pide como filtros (`filtros`) para el CSV del cluster y los conteos:
un filtro nuevo se agrega ahí y llega a los dos.

`crud.topic_shared_threads` es un alias: la función vive en `hilos_compartidos.py`, al lado de
`crud/`, porque es un cálculo con numpy y no una consulta.

Las dos partes que tienen reglas propias se detallan abajo.

## Las funciones de orquestación

`crud` tiene, en `schedules.py`, `runs.py` y `evaluaciones.py`, lo que usan los dos orquestadores:
detectar corridas colgadas, detener todo, resetear el día, seleccionar la próxima
tarea, tomarla y cerrarla.

Vive acá y no en `orchestrators/` por la misma regla de siempre: **nadie toca
MariaDB salvo db_manager**. La hora de reset y el máximo de ejecución
(`HORA_RESET` y `MAX_EXECUTION_TIME`) también son constantes de `crud` (en `schedules.py`),
porque la API las necesita para validar y no puede importar un orquestador. Las
funciones las reciben igual como parámetro explícito.

Un detalle a tener presente si escribís algo parecido: los orquestadores abren
**una sesión por ciclo**, no una eterna. MariaDB usa REPEATABLE READ, así que un
daemon que mantiene la transacción abierta sigue viendo la foto del momento en
que arrancó y nunca se entera de las filas nuevas.

## Las funciones de recolección

`crud` tiene también lo que usa [`lib/collectors`](../collectors/README.md): la ventana del
corpus, el orden en que se recorren los foros, el alta de hilos, las marcas de
agua y la inserción de mensajes.

Dos cosas de esas funciones no son detalles de implementación sino reglas:

- **Ninguna commitea.** El recolector agrupa los mensajes de un lote y el avance de
  la marca en una sola transacción. Si la marca avanzara sin los mensajes, la
  corrida siguiente arrancaría desde una marca que miente y esos mensajes no se
  recuperarían nunca — no es corrupción, es pérdida silenciosa.
- **El filtro de la ventana vive acá y no en cada recolector.** Es *la* regla que
  define el corpus, y repartirla entre seis implementaciones es garantizar que
  alguna quede distinta.

Y una que sorprende: `insertar_mensajes` compara **cantidades**, no presencia.
Seis personas pueden escribir lo mismo en el mismo segundo, y son seis mensajes
distintos; un conjunto los colapsaría a uno. Como el recolector relee cada hilo
entero, lo que hace es agregar la diferencia entre lo que trae la fuente y lo
que ya está.

`reconciliar_mensajes`, que usa YouTube, hace además la resta al revés: borra
lo guardado que la fuente ya no trae, con el mismo emparejamiento. El borrado
pasa por `borrar_mensajes`, que se lleva primero lo que cuelga de cada mensaje
(`message_versions`, `message_dt`) y baja `msg_qtty_ss` en cada snapshot cuyo
corte lo incluía. Si se borraría más de la mitad de un hilo y más de 20
mensajes, no escribe nada y lo devuelve como frenado.

## Aplicar y crear migraciones

Las dos cosas se pueden hacer desde el contenedor de `api` o desde tu máquina,
da igual:

| | Comando |
|---|---|
| **Aplicar** | `alembic upgrade head` (también `current` y `stamp`) |
| **Crear** | `alembic revision --autogenerate -m "..."` |

`autogenerate` escribe un archivo nuevo en `alembic/versions/`. Como
`docker-compose.yml` monta `./backend/lib` adentro del contenedor, ese archivo
queda en tu carpeta aunque lo generes por `docker exec`, listo para revisar y
commitear:

```bash
docker exec api sh -c 'cd /app/lib/db_manager && alembic revision --autogenerate -m "descripción corta del cambio"'
```

Para trabajar desde tu máquina necesitás el entorno local:

```bash
cd backend/lib/db_manager
python -m venv .venv
.venv/Scripts/activate            # Linux/macOS: source .venv/bin/activate
pip install -r requirements.txt
```

## Las herramientas

Se invocan como módulos desde `backend/`, porque `db_manager` es un paquete:

```bash
python -m lib.db_manager.menu       # explorar la base
python -m lib.db_manager.backup     # backups: generar, restaurar, listar, borrar
python -m lib.db_manager.corpus_io  # pasar el corpus a otra base
```

`corpus_io` mueve el corpus entre bases: la máquina que recolecta exporta un
`.zip` anclado a un snapshot, y cada quien lo importa en la suya. El import es un
upsert por clave primaria que no renumera, no borra y no toca las tablas de
análisis, así que los `run` de quien importa siguen en pie.

**Cómo se usa, de los dos lados, y por qué es seguro: [`corpus_io.md`](corpus_io.md).**

## Flujo normal de trabajo (cada vez que cambiás models.py)

```bash
# 1. Editás models.py: agregás una columna, una tabla, cambiás un tipo, etc.

# 2. Generás la migración (Alembic compara models.py vs la DB real)
alembic revision --autogenerate -m "descripción corta del cambio"

# 3. SIEMPRE revisás el archivo generado en alembic/versions/ antes de aplicar.
#    Ver "Lo que autogenerate NO detecta" más abajo.

# 4. Aplicás la migración a la base real
alembic upgrade head

# 5. Confirmás que tomó el cambio
alembic current
```

La migración generada es **código**: se commitea junto con el cambio a
`models.py`. Cuando tus compañeros hagan `git pull`, van a recibir el archivo
pero **su base no cambia sola** — cada uno tiene que correr `alembic upgrade
head` en su máquina. Si no lo hacen, su base queda vieja respecto al código y
van a ver errores de "columna no existe".

## Trabajando de a varios

Si dos personas generan una migración en paralelo desde el mismo punto, las dos
van a apuntar al mismo padre y el árbol queda bifurcado:

```
alembic upgrade head
# Error: Multiple head revisions are present for given argument 'head'
```

Se resuelve con `alembic merge <rev1> <rev2>`, que crea una migración que une
las dos ramas. **Pero eso une punteros, no contenido**: Alembic no valida que
los dos cambios sean compatibles entre sí. Para evitarlo, antes de abrir una PR
con una migración nueva conviene hacer `git pull` de `main` y verificar con
`alembic heads` que seguís partiendo de la punta actual; si cambió, regenerá tu
migración en vez de resolverlo con un merge después.

## Lo que autogenerate NO detecta

Estos casos hay que escribirlos a mano en el archivo generado:

- **Renombrar** una columna o tabla: lo ve como "borrar la vieja + crear la
  nueva", lo que pierde los datos. Corregir con
  `op.alter_column(..., new_column_name=...)` / `op.rename_table(...)`.
- **Cambios de primary key** (por ejemplo pasar de simple a compuesta): no los
  detecta. Se resuelven con `op.execute("ALTER TABLE ... DROP PRIMARY KEY, ADD
  PRIMARY KEY (...)")`.
- **`server_default`**: no compara defaults del servidor. Si un modelo declara
  `server_default='READY'`, la migración generada no lo va a emitir y hay que
  agregarlo a mano — sin él, un INSERT que no mencione la columna choca contra
  el `NOT NULL`.
- **Nombres de foreign key**: emite `op.create_foreign_key(None, ...)`. Sin
  nombre, MariaDB las llama `1`, `2`… y el número depende de cuántas haya en la
  tabla, lo que vuelve frágil el `downgrade` — que además sale como
  `op.drop_constraint(None, ...)` y directamente falla. **Nombralas siempre.**
- **Columnas `NOT NULL` sobre tablas que ya tienen filas**: autogenerate las
  agrega directo, y MariaDB rellena las filas existentes con `0`/`''`. Si
  además hay una foreign key, la migración explota con un error 1452. El patrón
  correcto es: agregar la columna *nullable* → poblarla con un `UPDATE` → recién
  ahí ponerla `NOT NULL` y agregar las constraints.

Regla general: probá la migración contra una copia con datos reales, no solo
contra una base vacía. Varios de estos casos solo fallan cuando hay filas. Y
corré el `downgrade` antes de commitear: es el camino que nadie prueba y el que
más se rompe.

> Alembic **sí** compara tipos desde la 1.12: `compare_type` viene en `True` por
> default y no hace falta habilitarlo en `env.py`. Verificado con 1.18.5, que
> detectó solo un cambio de valores en un ENUM.

## Cambiar valores de un ENUM

Un caso que aparece seguido acá y que tiene su truco. Antes del `ALTER` hay que
dejar la tabla en un estado que el tipo nuevo acepte, o `STRICT_TRANS_TABLES`
corta la migración:

```python
op.execute(
    "UPDATE schedule SET status_s = 'ERROR' "
    "WHERE status_s IS NOT NULL AND status_s NOT IN (...los valores nuevos...)"
)
op.alter_column('schedule', 'status_s', type_=mysql.ENUM(*ESTADOS_NUEVOS), ...)
```

Y lo mismo en el `downgrade`, al revés: un valor que sólo existe en el ENUM nuevo
hay que colapsarlo antes de volver al viejo.

## Comandos de referencia

| Comando | Para qué |
|---|---|
| `alembic revision --autogenerate -m "msg"` | Generar migración a partir de cambios en `models.py` |
| `alembic upgrade head` | Aplicar todas las migraciones pendientes |
| `alembic upgrade +1` | Aplicar solo la próxima migración |
| `alembic downgrade -1` | Revertir la última migración aplicada |
| `alembic current` | Ver en qué revisión está la DB |
| `alembic heads` | Ver las puntas del árbol (más de una = hay que mergear) |
| `alembic history --verbose` | Ver todas las migraciones creadas, en orden |
| `alembic check` | Detectar si `models.py` tiene cambios sin migrar |
| `alembic stamp <rev>` | Marcar como aplicado sin ejecutar SQL (solo para sincronizar, no para uso normal) |

## Errores típicos

**`NoSuchModuleError: Can't load plugin: sqlalchemy.dialects:driver`**
`env.py` no está tomando la URL real de `.env` — está usando el placeholder del
`alembic.ini`. Revisar que inyecte `DATABASE_URL` en `run_migrations_online()`
antes de crear el engine.

**La migración autogenerada sale vacía cuando esperabas un cambio**
`models.py` y la DB ya coinciden. Revisar que hayas guardado el cambio.

**`Can't locate revision identified by '<rev>'`**
La base está marcada en una revisión que ya no existe entre los archivos de
`alembic/versions/`. Pasa después de un squash o si alguien borró migraciones.
Se resuelve con `alembic stamp <revision_actual> --purge`, que limpia la tabla
de versión antes de marcar la nueva.

## Nota sobre el historial

La primera migración (`estado inicial del schema`) crea el esquema completo de
una. No hay historial anterior a propósito: la cadena previa documentaba cómo la
base local de un solo integrante fue mutando a mano, no la historia del equipo,
y se consolidó (squash) en este punto cero. De acá en adelante, cada cambio se
suma como una migración incremental normal.
