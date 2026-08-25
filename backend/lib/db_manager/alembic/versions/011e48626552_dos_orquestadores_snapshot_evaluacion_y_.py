"""dos orquestadores: snapshot, evaluacion y run como cola

Revision ID: 011e48626552
Revises: 76cb73e91bbf
Create Date: 2026-08-23 22:00:09.432317

Generada con `autogenerate` y corregida a mano en tres puntos, todos
documentados en el README de db_manager:

- FK con nombre explícito (sin nombre MariaDB las llama `1`, `2`… y el downgrade
  queda frágil).
- Normalizar los valores antes de tocar los ENUM, o STRICT_TRANS_TABLES corta.
- `server_default` en las columnas de estado: autogenerate no lo emite.

`schedule.status_s` pasa a NOT NULL porque el orquestador selecciona por
`status_s = 'READY'`: una fila en NULL sería un job invisible.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import mysql


# revision identifiers, used by Alembic.
revision: str = '011e48626552'
down_revision: Union[str, Sequence[str], None] = '76cb73e91bbf'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


# Literales y no importados de models.py: una migración describe el esquema en un
# momento dado.
ESTADOS_NUEVOS = ("READY", "RUNNING", "FINISHED", "INTERRUPTED", "ERROR")
ESTADOS_VIEJOS = ("READY", "INITIATING", "RUNNING", "FINISHED", "PAUSED", "ERROR")


def upgrade() -> None:
    """Suma snapshot y evaluación, y convierte run en cola de trabajo."""

    # snapshot va antes que la FK de run; evaluation_method antes que evaluation.
    op.create_table('snapshot',
    sa.Column('id_ss', sa.Integer(), autoincrement=True, nullable=False),
    sa.Column('name_ss', sa.String(length=100), nullable=False),
    sa.Column('max_id_m_ss', sa.BigInteger(), nullable=False),
    sa.Column('desc_ss', sa.String(length=500), nullable=True),
    sa.Column('msg_qtty_ss', sa.Integer(), nullable=True),
    sa.Column('date_ss', sa.TIMESTAMP(), nullable=True),
    sa.PrimaryKeyConstraint('id_ss')
    )
    op.create_table('evaluation_method',
    sa.Column('id_em', sa.Integer(), autoincrement=True, nullable=False),
    sa.Column('name_em', sa.String(length=50), nullable=False),
    sa.Column('desc_em', sa.String(length=500), nullable=True),
    sa.PrimaryKeyConstraint('id_em')
    )
    op.create_table('evaluation',
    sa.Column('id_r', sa.Integer(), nullable=False),
    sa.Column('id_em', sa.Integer(), nullable=False),
    sa.Column('status_ev', mysql.ENUM(*ESTADOS_NUEVOS),
              server_default='READY', nullable=False),
    sa.Column('results_ev', sa.JSON(), nullable=True),
    sa.ForeignKeyConstraint(['id_r'], ['run.id_r'], name='fk_evaluation_run'),
    sa.ForeignKeyConstraint(['id_em'], ['evaluation_method.id_em'],
                            name='fk_evaluation_method'),
    sa.PrimaryKeyConstraint('id_r', 'id_em')
    )

    # run pasa a ser la cola. La tabla está vacía, así que status_r entra NOT NULL
    # de una, sin el patrón agregar nullable → poblar → constraint.
    op.add_column('run', sa.Column('id_ss', sa.Integer(), nullable=True))
    op.create_foreign_key('fk_run_snapshot', 'run', 'snapshot', ['id_ss'], ['id_ss'])
    op.add_column('run', sa.Column('params_r', sa.JSON(), nullable=True))
    op.add_column('run', sa.Column('status_r', mysql.ENUM(*ESTADOS_NUEVOS),
                                   server_default='READY', nullable=False))
    # Sin modelo = corrida de sólo preprocesamiento.
    op.alter_column('run', 'id_mdl',
                    existing_type=mysql.INTEGER(display_width=11),
                    nullable=True)

    # Los dos UPDATE dejan la tabla en un estado que el ALTER acepta.
    op.execute(
        "UPDATE schedule SET status_s = 'ERROR' "
        "WHERE status_s IS NOT NULL "
        "  AND status_s NOT IN ('READY','RUNNING','FINISHED','INTERRUPTED','ERROR')"
    )
    op.execute("UPDATE schedule SET status_s = 'READY' WHERE status_s IS NULL")
    op.alter_column('schedule', 'status_s',
                    existing_type=mysql.ENUM(*ESTADOS_VIEJOS),
                    type_=mysql.ENUM(*ESTADOS_NUEVOS),
                    server_default='READY',
                    nullable=False)
    # El motivo del fallo pasa al log JSONL de la corrida.
    op.drop_column('schedule', 'last_error_s')


def downgrade() -> None:
    """Vuelve al esquema anterior. `last_error_s` vuelve vacía."""

    op.add_column('schedule', sa.Column('last_error_s', mysql.VARCHAR(length=500),
                                        nullable=True))
    # INTERRUPTED no existe en el ENUM viejo: se colapsa antes del ALTER.
    op.execute("UPDATE schedule SET status_s = 'ERROR' WHERE status_s = 'INTERRUPTED'")
    op.alter_column('schedule', 'status_s',
                    existing_type=mysql.ENUM(*ESTADOS_NUEVOS),
                    type_=mysql.ENUM(*ESTADOS_VIEJOS),
                    server_default=None,
                    nullable=True)

    # id_mdl vuelve a NOT NULL: si hubiera runs sin modelo, falla. Es correcto:
    # el esquema viejo no tiene dónde ponerlos.
    op.alter_column('run', 'id_mdl',
                    existing_type=mysql.INTEGER(display_width=11),
                    nullable=False)
    op.drop_column('run', 'status_r')
    op.drop_column('run', 'params_r')
    op.drop_constraint('fk_run_snapshot', 'run', type_='foreignkey')
    op.drop_column('run', 'id_ss')

    op.drop_table('evaluation')
    op.drop_table('evaluation_method')
    op.drop_table('snapshot')
