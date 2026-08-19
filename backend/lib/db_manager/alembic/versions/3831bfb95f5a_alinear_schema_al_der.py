"""alinear schema al DER

Revision ID: 3831bfb95f5a
Revises: d12ec8fba69c
Create Date: 2026-08-16 03:44:50.074004

Escrita a mano, no con `autogenerate`. Siete de los cambios son renombres, y
autogenerate los traduce como borrar la columna vieja y crear una nueva, lo que
destruye los datos.

Dos detalles de MariaDB que condicionan cómo está escrita:

- Los renombres usan `RENAME COLUMN` y no `CHANGE` (que es lo que emite
  `op.alter_column`). `CHANGE` obliga a repetir el tipo completo y, si no se
  reproduce exacto, se pierde lo que no se declara: probado sobre `embedding`,
  un `CHANGE` a LONGTEXT borra el CHECK `json_valid()` y la collation
  utf8mb4_bin. `RENAME COLUMN` preserva tipo, collation y constraints.
- Las FK de la migración inicial se crearon sin nombre, así que MariaDB las
  llamó `1` y `2`. Ese nombre no se puede hardcodear: una base que ya pasó por
  el downgrade de esta migración las tiene con los nombres explícitos que se les
  dan acá. Se resuelven contra information_schema en `_drop_fk`.

Toda columna que pase a NOT NULL sobre una tabla con filas sigue el patrón
agregar nullable → poblar → recién ahí la constraint. Es lo que le faltó a
d12ec8fba69c y la dejó inaplicable.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import mysql


# revision identifiers, used by Alembic.
revision: str = '3831bfb95f5a'
down_revision: Union[str, Sequence[str], None] = 'd12ec8fba69c'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


ESTADOS_SCHEDULE = ("READY", "INITIATING", "RUNNING", "FINISHED", "PAUSED", "ERROR")


def _drop_fk(tabla: str, columna: str, referenciada: str) -> None:
    """Da de baja la FK que sale de `tabla.columna` hacia `referenciada`,
    resolviendo su nombre real contra information_schema.

    Hace falta porque el nombre varía según cómo se creó la base: las FK de la
    migración inicial quedaron como `1` y `2`, mientras que una base que pasó
    por el downgrade de esta migración las tiene con nombre explícito. Un
    identificador puramente numérico además necesita backticks.
    """
    bind = op.get_bind()
    nombre = bind.execute(sa.text("""
        SELECT CONSTRAINT_NAME
          FROM information_schema.KEY_COLUMN_USAGE
         WHERE TABLE_SCHEMA = DATABASE()
           AND TABLE_NAME = :tabla
           AND COLUMN_NAME = :columna
           AND REFERENCED_TABLE_NAME = :referenciada
         LIMIT 1
    """), {"tabla": tabla, "columna": columna, "referenciada": referenciada}).scalar()

    if nombre is None:
        raise RuntimeError(
            f"No se encontró la FK {tabla}.{columna} -> {referenciada}. "
            "La base no está en el estado que esta migración espera."
        )
    op.execute(f"ALTER TABLE `{tabla}` DROP FOREIGN KEY `{nombre}`")


def upgrade() -> None:
    """Alinea el esquema con el DER."""

    # ── 1. Tablas nuevas del modelo de preprocesamiento ──────────────────────
    op.create_table('preprocessing',
    sa.Column('id_p', sa.Integer(), autoincrement=True, nullable=False),
    sa.Column('name_p', sa.String(length=100), nullable=False),
    sa.Column('date_p', sa.TIMESTAMP(), nullable=True),
    sa.Column('desc_p', sa.String(length=500), nullable=True),
    sa.Column('version_p', sa.String(length=20), nullable=False),
    sa.Column('params_p', sa.JSON(), nullable=True),
    sa.PrimaryKeyConstraint('id_p')
    )
    op.create_table('preprocessing_pipeline',
    sa.Column('id_pp', sa.Integer(), autoincrement=True, nullable=False),
    sa.Column('name_pp', sa.String(length=100), nullable=False),
    sa.Column('desc_pp', sa.String(length=500), nullable=True),
    sa.PrimaryKeyConstraint('id_pp')
    )
    op.create_table('model',
    sa.Column('id_mdl', sa.Integer(), autoincrement=True, nullable=False),
    sa.Column('name_mdl', sa.String(length=100), nullable=False),
    sa.Column('params_mdl', sa.JSON(), nullable=True),
    sa.Column('desc_mdl', sa.String(length=500), nullable=True),
    sa.PrimaryKeyConstraint('id_mdl')
    )
    op.create_table('pipeline_sequence',
    sa.Column('id_p', sa.Integer(), nullable=False),
    sa.Column('id_pp', sa.Integer(), nullable=False),
    sa.Column('order_ps', sa.Integer(), nullable=False),
    sa.ForeignKeyConstraint(['id_p'], ['preprocessing.id_p'], ),
    sa.ForeignKeyConstraint(['id_pp'], ['preprocessing_pipeline.id_pp'], ),
    sa.PrimaryKeyConstraint('id_p', 'id_pp')
    )

    # ── 2. Migrar stop_words al pipeline legacy ──────────────────────────────
    # Se migra solo lo que está realmente en uso: las filas de stop_words sin
    # referencias desde message_versions se descartan. El id se conserva
    # (id_sw -> id_pp es la identidad), así que el mapeo posterior es directo.
    #
    # En una base recién creada estos INSERT no insertan nada y el resto de la
    # migración corre igual sobre tablas vacías.
    op.execute("""
        INSERT INTO preprocessing_pipeline (id_pp, name_pp, desc_pp)
        SELECT sw.id_sw, sw.version_sw, sw.desc_sw
          FROM stop_words sw
         WHERE EXISTS (SELECT 1 FROM message_versions mv WHERE mv.id_sw = sw.id_sw)
    """)
    op.execute("""
        INSERT INTO preprocessing (id_p, name_p, date_p, desc_p, version_p, params_p)
        SELECT sw.id_sw,
               CONCAT('limpieza legacy: ', sw.version_sw),
               sw.date_sw,
               'Anterior al versionado. Pasos y parametros desconocidos.',
               'pre-versionado',
               NULL
          FROM stop_words sw
         WHERE EXISTS (SELECT 1 FROM message_versions mv WHERE mv.id_sw = sw.id_sw)
    """)
    op.execute("""
        INSERT INTO pipeline_sequence (id_p, id_pp, order_ps)
        SELECT sw.id_sw, sw.id_sw, 1
          FROM stop_words sw
         WHERE EXISTS (SELECT 1 FROM message_versions mv WHERE mv.id_sw = sw.id_sw)
    """)

    # ── 3. message_versions: repuntar la FK y reconstruir la PK ──────────────
    op.add_column('message_versions', sa.Column('id_pp', sa.Integer(), nullable=True))
    op.add_column('message_versions', sa.Column('date_mv', sa.TIMESTAMP(), nullable=True))

    # date_mv sale de stop_words.date_sw: es la fecha real en que se generó ese
    # texto limpio. COALESCE por si alguna fila legacy la tuviera en NULL.
    op.execute("""
        UPDATE message_versions mv
          JOIN stop_words sw ON sw.id_sw = mv.id_sw
           SET mv.id_pp   = sw.id_sw,
               mv.date_mv = COALESCE(sw.date_sw, NOW())
    """)

    op.alter_column('message_versions', 'id_pp',
                    existing_type=sa.Integer(), nullable=False)
    op.alter_column('message_versions', 'date_mv',
                    existing_type=sa.TIMESTAMP(), nullable=False)

    # La FK a stop_words tiene que caer antes de tocar la PK y la columna.
    _drop_fk('message_versions', 'id_sw', 'stop_words')
    # DROP y ADD en una sola sentencia: MariaDB no admite quedarse sin PK.
    op.execute("ALTER TABLE message_versions DROP PRIMARY KEY, ADD PRIMARY KEY (id_m, id_pp)")
    # Con nombre explícito: las FK sin nombrar quedan como `1`, `2`… y el número
    # depende de cuántas haya, lo que vuelve frágil el downgrade.
    op.create_foreign_key('fk_message_versions_pipeline', 'message_versions',
                          'preprocessing_pipeline', ['id_pp'], ['id_pp'])
    op.drop_column('message_versions', 'id_sw')

    op.execute("ALTER TABLE message_versions RENAME COLUMN clean_message TO clean_message_mv")
    op.execute("ALTER TABLE message_versions RENAME COLUMN embedding TO embedding_mv")

    # ── 4. run: repuntar a preprocessing_pipeline y sumar el modelo ──────────
    # La tabla está vacía, así que id_mdl puede entrar NOT NULL de una.
    _drop_fk('run', 'id_sw', 'stop_words')
    op.execute("ALTER TABLE run RENAME COLUMN id_sw TO id_pp")
    op.create_foreign_key('fk_run_pipeline', 'run', 'preprocessing_pipeline',
                          ['id_pp'], ['id_pp'])
    op.add_column('run', sa.Column('id_mdl', sa.Integer(), nullable=False))
    op.create_foreign_key('fk_run_model', 'run', 'model', ['id_mdl'], ['id_mdl'])

    # ── 5. schedule: ENUM de estados y columna de error ──────────────────────
    op.add_column('schedule', sa.Column('last_error_s', sa.String(length=500), nullable=True))
    # La fila existente tiene 'quota_exhausted', que no es ninguno de los seis
    # valores. Se preserva el motivo original antes de normalizar el estado; sin
    # esto el ALTER a ENUM falla con STRICT_TRANS_TABLES.
    op.execute("""
        UPDATE schedule
           SET last_error_s = status_s,
               status_s     = 'ERROR'
         WHERE status_s IS NOT NULL
           AND status_s NOT IN ('READY','INITIATING','RUNNING','FINISHED','PAUSED','ERROR')
    """)
    op.alter_column('schedule', 'status_s',
                    existing_type=mysql.VARCHAR(length=20),
                    type_=mysql.ENUM(*ESTADOS_SCHEDULE),
                    existing_nullable=True)
    op.execute("ALTER TABLE schedule RENAME COLUMN window_start_time TO window_start_time_s")

    # ── 6. Renombres sobre tablas vacías ─────────────────────────────────────
    op.execute("ALTER TABLE `user` RENAME COLUMN name_user TO name_u")
    op.execute("ALTER TABLE thread_dt RENAME COLUMN probability_td TO probability_tdt")
    op.execute("ALTER TABLE message_dt RENAME COLUMN probability_md TO probability_mdt")

    # ── 7. stop_words queda sin referencias ──────────────────────────────────
    op.drop_table('stop_words')


def downgrade() -> None:
    """Vuelve al esquema anterior.

    Reconstruye stop_words desde preprocessing_pipeline y preprocessing. Lo que
    no se puede recuperar es `model`: los id_mdl de run se pierden, porque el
    esquema viejo no tiene dónde guardarlos.
    """

    # ── 7. Recrear stop_words ────────────────────────────────────────────────
    op.create_table('stop_words',
    sa.Column('id_sw', sa.Integer(), autoincrement=True, nullable=False),
    sa.Column('date_sw', sa.TIMESTAMP(), nullable=True),
    sa.Column('desc_sw', sa.String(length=500), nullable=True),
    sa.Column('version_sw', sa.String(length=20), nullable=False),
    sa.PrimaryKeyConstraint('id_sw')
    )
    op.execute("""
        INSERT INTO stop_words (id_sw, date_sw, desc_sw, version_sw)
        SELECT pp.id_pp, p.date_p, pp.desc_pp, pp.name_pp
          FROM preprocessing_pipeline pp
          LEFT JOIN preprocessing p ON p.id_p = pp.id_pp
    """)

    # ── 6. Deshacer los renombres de tablas vacías ───────────────────────────
    op.execute("ALTER TABLE message_dt RENAME COLUMN probability_mdt TO probability_md")
    op.execute("ALTER TABLE thread_dt RENAME COLUMN probability_tdt TO probability_td")
    op.execute("ALTER TABLE `user` RENAME COLUMN name_u TO name_user")

    # ── 5. schedule ──────────────────────────────────────────────────────────
    op.execute("ALTER TABLE schedule RENAME COLUMN window_start_time_s TO window_start_time")
    op.alter_column('schedule', 'status_s',
                    existing_type=mysql.ENUM(*ESTADOS_SCHEDULE),
                    type_=mysql.VARCHAR(length=20),
                    existing_nullable=True)
    # Devolver el motivo original al estado, como estaba antes de la migración.
    op.execute("""
        UPDATE schedule
           SET status_s = last_error_s
         WHERE last_error_s IS NOT NULL AND status_s = 'ERROR'
    """)
    op.drop_column('schedule', 'last_error_s')

    # ── 4. run ───────────────────────────────────────────────────────────────
    op.drop_constraint('fk_run_model', 'run', type_='foreignkey')
    op.drop_column('run', 'id_mdl')
    op.drop_constraint('fk_run_pipeline', 'run', type_='foreignkey')
    op.execute("ALTER TABLE run RENAME COLUMN id_pp TO id_sw")
    op.create_foreign_key('fk_run_stop_words', 'run', 'stop_words', ['id_sw'], ['id_sw'])

    # ── 3. message_versions ──────────────────────────────────────────────────
    op.execute("ALTER TABLE message_versions RENAME COLUMN embedding_mv TO embedding")
    op.execute("ALTER TABLE message_versions RENAME COLUMN clean_message_mv TO clean_message")
    op.add_column('message_versions', sa.Column('id_sw', sa.Integer(), nullable=True))
    op.execute("UPDATE message_versions SET id_sw = id_pp")
    op.alter_column('message_versions', 'id_sw',
                    existing_type=sa.Integer(), nullable=False)
    op.drop_constraint('fk_message_versions_pipeline', 'message_versions', type_='foreignkey')
    op.execute("ALTER TABLE message_versions DROP PRIMARY KEY, ADD PRIMARY KEY (id_m, id_sw)")
    op.create_foreign_key('fk_message_versions_stop_words', 'message_versions',
                          'stop_words', ['id_sw'], ['id_sw'])
    op.drop_column('message_versions', 'id_pp')
    op.drop_column('message_versions', 'date_mv')

    # ── 1-2. Tablas nuevas ───────────────────────────────────────────────────
    op.drop_table('pipeline_sequence')
    op.drop_table('model')
    op.drop_table('preprocessing_pipeline')
    op.drop_table('preprocessing')
