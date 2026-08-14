---
name: 🗄️ Cambio en base de datos
about: Cambios de schema, models.py o migraciones de Alembic
title: '[DB] '
labels: ''
assignees: ''
---

## Descripción
<!-- Qué cambia en la base y por qué. Dos o tres líneas alcanzan. -->


## Qué toca
- [ ] `models.py` — tablas, columnas, tipos, constraints
- [ ] Migración de Alembic — archivo nuevo en `alembic/versions/`
- [ ] Datos existentes — backfill, limpieza o corrección de filas ya cargadas

## Módulos afectados
<!-- Opcional: marcá los que se van a tocar. -->
- [ ] `mariadb`
- [ ] `db_manager`
- [ ] `nlp_processor`
- [ ] `orchestrator`
- [ ] `api`
- [ ] `frontend`

## Checklist de la migración
<!-- Detalle completo en el README de db_manager (link abajo). -->
- [ ] Migración generada con `alembic revision --autogenerate -m "..."`
- [ ] Archivo generado revisado a mano antes de aplicarlo
- [ ] Aplicada con `alembic upgrade head` y verificada con `alembic current`
- [ ] Probada contra una copia con datos reales, no solo contra una base vacía

> [!CAUTION]
> `autogenerate` **no** detecta estos casos — hay que escribirlos a mano:
> renombres de tabla o columna (los ve como borrar + crear, y se pierden los
> datos), cambios de primary key, cambios de tipo, y columnas `NOT NULL` sobre
> tablas que ya tienen filas.
>
> Ver [db_manager/README.md](https://github.com/pachecus/uy-social-topic-modeling/blob/main/backend/lib/db_manager/README.md)
