## Flujo normal de trabajo (cada vez que cambiás models.py)
 
```bash
# 1. Editás models.py: agregás una columna, una tabla, cambiás un tipo, etc.
 
# 2. Generás la migración (Alembic compara models.py vs la DB real)
alembic revision --autogenerate -m "descripción corta del cambio"
 
# 3. SIEMPRE revisás el archivo generado en alembic/versions/ antes de aplicar.
#    Autogenerate no detecta todo perfecto: renombrar una columna, por
#    ejemplo, suele aparecer como "drop columna vieja + add columna nueva"
#    en vez de un rename, y eso te haría perder los datos de esa columna
#    si no lo corregís a mano.
 
# 4. Aplicás la migración a la base real
alembic upgrade head
 
# 5. Confirmás que tomó el cambio
alembic current
```
 
## Primera vez en una base que ya tiene datos (caso ya resuelto)
 
Si la DB ya existe con datos (como pasó con `INIT.sql`), el primer paso es
"sincronizar" Alembic con la realidad sin que intente recrear nada:
 
```bash
alembic revision --autogenerate -m "estado inicial"
# debería salir prácticamente vacía (upgrade() con solo "pass"),
# porque models.py ya coincide con lo que existe en la DB
 
alembic stamp head
# marca esa migración como aplicada SIN ejecutar SQL
```
 
A partir de ahí, cualquier cambio futuro sigue el "flujo normal" de arriba.
 
## Comandos de referencia
 
| Comando | Para qué |
|---|---|
| `alembic revision --autogenerate -m "msg"` | Generar migración a partir de cambios en `models.py` |
| `alembic upgrade head` | Aplicar todas las migraciones pendientes |
| `alembic upgrade +1` | Aplicar solo la próxima migración |
| `alembic downgrade -1` | Revertir la última migración aplicada |
| `alembic downgrade base` | Revertir todo |
| `alembic current` | Ver en qué revisión está la DB |
| `alembic history --verbose` | Ver todas las migraciones creadas, en orden |
| `alembic show <revision_id>` | Ver el detalle de una migración puntual |
| `alembic stamp head` | Marcar como aplicado sin ejecutar SQL (solo para sincronizar, no para uso normal) |
| `alembic check` | Detectar si `models.py` tiene cambios sin migrar |
 
## Errores típicos
 
**`NoSuchModuleError: Can't load plugin: sqlalchemy.dialects:driver`**
Significa que `env.py` no está tomando la URL real de `.env` — está
usando el placeholder del `alembic.ini`. Revisar que `env.py` inyecte
`DATABASE_URL` en `run_migrations_online()` antes de crear el engine.
 
**La migración autogenerada sale vacía cuando esperabas un cambio**
`models.py` y la DB ya coinciden. Revisar que realmente guardaste el
cambio en `models.py` antes de correr `--autogenerate`.
 
**Autogenerate "no ve" un cambio de tipo de columna**
Por default Alembic no compara tipos de columna entre sí (solo
presencia/ausencia). Si necesitás detectar cambios de tipo, hay que
habilitar `compare_type=True` en `context.configure()` dentro de
`env.py`.
 
**Renombré una columna y la migración la borra y crea una nueva**
Autogenerate no detecta renombres, los ve como drop + add. Si el cambio
es un rename, hay que editar el script generado a mano y usar
`op.alter_column(..., new_column_name=...)` en vez de lo que generó
automáticamente, para no perder los datos de esa columna.
