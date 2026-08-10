# db_manager

Único punto de acceso a la base MariaDB. Vive en `backend/lib/`: `api` y
`orchestrator` lo importan como **librería Python** en su propio proceso — no
es un servicio con puerto propio, y nadie más se conecta a la base por su
cuenta.

Hay **dos bases con el mismo esquema**: la viva (`DB_NAME`), que el orquestador
llena todos los días, y la congelada (`DB_NAME_FROZEN`), una foto del corpus
para que los experimentos den resultados comparables. Todo apunta a la viva por
defecto.

| Archivo | Qué es |
|---|---|
| `models.py` | Modelos SQLAlchemy. **Fuente de verdad del esquema.** |
| `database.py` | Engine y sesiones. Todo lo demás importa la conexión desde acá. |
| `crud.py` | Funciones de lectura/escritura sobre una `session` ya abierta. |
| `menu.py` | Menú interactivo para explorar la base (foros, threads, mensajes, consola SQL). |
| `backup.py` | Backups: generar, restaurar, listar, borrar y **congelar el corpus**. |
| `alembic/` | Migraciones versionadas del esquema. |

## Puesta en marcha

Está en el [README de la raíz](../../../README.md). En resumen: la misma cadena
de migraciones se corre dos veces, una por base. Cada una lleva su propio
`alembic_version`, así que no hace falta la plantilla multidb de Alembic.

## Aplicar vs. crear migraciones

No es lo mismo y conviene tenerlo claro:

| | Dónde se corre |
|---|---|
| **Aplicar** (`upgrade`, `current`, `stamp`) | Desde el contenedor o desde tu máquina, da igual. |
| **Crear** (`revision --autogenerate`) | **Solo desde tu máquina.** |

`autogenerate` escribe un archivo nuevo en `alembic/versions/`. La imagen copia
el código con `COPY`, no lo monta: un archivo creado adentro del contenedor
desaparece cuando se lo recrea. Si generás una migración por `docker exec`, la
perdés.

Para crear migraciones necesitás el entorno local:

```bash
cd backend/lib/db_manager
python -m venv .venv
.venv/Scripts/activate            # Linux/macOS: source .venv/bin/activate
pip install -r requirements.txt
```

## Las herramientas

Se invocan como módulos desde `backend/`, porque `db_manager` es un paquete:

```bash
python -m lib.db_manager.menu      # explorar la base
python -m lib.db_manager.backup    # backups y congelar el corpus
```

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
- **Cambios de tipo** de una columna: por default no compara tipos, solo
  presencia/ausencia. Se puede habilitar con `compare_type=True` en
  `context.configure()` dentro de `env.py`.
- **Columnas `NOT NULL` sobre tablas que ya tienen filas**: autogenerate las
  agrega directo, y MariaDB rellena las filas existentes con `0`/`''`. Si
  además hay una foreign key, la migración explota con un error 1452. El patrón
  correcto es: agregar la columna *nullable* → poblarla con un `UPDATE` → recién
  ahí ponerla `NOT NULL` y agregar las constraints.

Regla general: probá la migración contra una copia con datos reales, no solo
contra una base vacía. Varios de estos casos solo fallan cuando hay filas.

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
