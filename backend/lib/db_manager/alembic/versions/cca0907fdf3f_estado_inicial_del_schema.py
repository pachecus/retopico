"""estado inicial del schema

Revision ID: cca0907fdf3f
Revises: 
Create Date: 2026-08-03 22:16:11.655220

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import mysql

# revision identifiers, used by Alembic.
revision: str = 'cca0907fdf3f'
down_revision: Union[str, Sequence[str], None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Crea el esquema completo desde cero.

    Punto cero del versionado: reemplaza (squash) la cadena de migraciones
    anterior, que documentaba cómo la base de un solo integrante fue mutando
    a mano —columnas legacy creadas para borrarse después, renames, arreglos
    puntuales— y no la historia del equipo. Desde acá, cada cambio de schema
    se suma como una migración incremental nueva.
    """
    op.create_table('social_media',
    sa.Column('id_sm', sa.Integer(), autoincrement=True, nullable=False),
    sa.Column('name_sm', sa.String(length=50), nullable=False),
    sa.PrimaryKeyConstraint('id_sm')
    )
    op.create_table('stop_words',
    sa.Column('id_sw', sa.Integer(), autoincrement=True, nullable=False),
    sa.Column('date_sw', sa.TIMESTAMP(), nullable=True),
    sa.Column('desc_sw', sa.String(length=500), nullable=True),
    sa.Column('version_sw', sa.String(length=20), nullable=False),
    sa.PrimaryKeyConstraint('id_sw')
    )
    op.create_table('user',
    sa.Column('id_u', mysql.TINYINT(), autoincrement=True, nullable=False),
    sa.Column('name_user', sa.String(length=100), nullable=False),
    sa.PrimaryKeyConstraint('id_u')
    )
    op.create_table('forum',
    sa.Column('id_f', sa.Integer(), autoincrement=True, nullable=False),
    sa.Column('id_sm', sa.Integer(), nullable=False),
    sa.Column('name_f', sa.String(length=200), nullable=False),
    sa.Column('last_update_f', sa.TIMESTAMP(), nullable=True),
    sa.ForeignKeyConstraint(['id_sm'], ['social_media.id_sm'], ),
    sa.PrimaryKeyConstraint('id_f')
    )
    op.create_table('run',
    sa.Column('id_r', sa.Integer(), autoincrement=True, nullable=False),
    sa.Column('id_u', mysql.TINYINT(), nullable=False),
    sa.Column('id_sw', sa.Integer(), nullable=False),
    sa.Column('date_r', sa.TIMESTAMP(), nullable=True),
    sa.Column('desc_r', sa.String(length=500), nullable=True),
    sa.Column('topic_qtty_r', sa.Integer(), nullable=True),
    sa.ForeignKeyConstraint(['id_sw'], ['stop_words.id_sw'], ),
    sa.ForeignKeyConstraint(['id_u'], ['user.id_u'], ),
    sa.PrimaryKeyConstraint('id_r', 'id_u')
    )
    op.create_table('schedule',
    sa.Column('id_schedule', sa.Integer(), autoincrement=True, nullable=False),
    sa.Column('id_sm', sa.Integer(), nullable=False),
    sa.Column('service_s', sa.String(length=100), nullable=False),
    sa.Column('enabled_s', sa.BOOLEAN(), nullable=True),
    sa.Column('window_start_time', sa.Date(), nullable=True),
    sa.Column('last_run_s', sa.TIMESTAMP(), nullable=True),
    sa.Column('status_s', sa.String(length=20), nullable=True),
    sa.Column('script_path', sa.String(length=200), nullable=True),
    sa.ForeignKeyConstraint(['id_sm'], ['social_media.id_sm'], ),
    sa.PrimaryKeyConstraint('id_schedule'),
    sa.UniqueConstraint('id_sm')
    )
    op.create_table('dynamic_topics',
    sa.Column('id_dt', sa.Integer(), autoincrement=True, nullable=False),
    sa.Column('id_r', sa.Integer(), nullable=False),
    sa.Column('id_u', mysql.TINYINT(), nullable=False),
    sa.Column('name_dt', sa.String(length=100), nullable=True),
    sa.ForeignKeyConstraint(['id_r', 'id_u'], ['run.id_r', 'run.id_u'], ),
    sa.PrimaryKeyConstraint('id_dt')
    )
    op.create_index('ix_dynamic_topics_run', 'dynamic_topics', ['id_r', 'id_u'], unique=False)
    op.create_table('thread',
    sa.Column('id_t', sa.Integer(), autoincrement=True, nullable=False),
    sa.Column('id_f', sa.Integer(), nullable=False),
    sa.Column('name_t', sa.String(length=200), nullable=False),
    sa.Column('last_update_t', sa.TIMESTAMP(), nullable=True),
    sa.ForeignKeyConstraint(['id_f'], ['forum.id_f'], ),
    sa.PrimaryKeyConstraint('id_t')
    )
    op.create_table('messages',
    sa.Column('id_m', mysql.BIGINT().with_variant(sa.Integer(), 'sqlite'), autoincrement=True, nullable=False),
    sa.Column('id_t', sa.Integer(), nullable=False),
    sa.Column('message_m', mysql.TEXT(), nullable=False),
    sa.Column('date_m', sa.TIMESTAMP(), nullable=False),
    sa.Column('language_m', sa.String(length=10), nullable=True),
    sa.ForeignKeyConstraint(['id_t'], ['thread.id_t'], ),
    sa.PrimaryKeyConstraint('id_m')
    )
    op.create_table('thread_dt',
    sa.Column('id_t', sa.Integer(), nullable=False),
    sa.Column('id_dt', sa.Integer(), nullable=False),
    sa.Column('probability_td', sa.Float(), nullable=True),
    sa.ForeignKeyConstraint(['id_dt'], ['dynamic_topics.id_dt'], ),
    sa.ForeignKeyConstraint(['id_t'], ['thread.id_t'], ),
    sa.PrimaryKeyConstraint('id_t', 'id_dt')
    )
    op.create_table('message_dt',
    sa.Column('id_m', mysql.BIGINT().with_variant(sa.Integer(), 'sqlite'), nullable=False),
    sa.Column('id_dt', sa.Integer(), nullable=False),
    sa.Column('probability_md', sa.Float(), nullable=True),
    sa.ForeignKeyConstraint(['id_dt'], ['dynamic_topics.id_dt'], ),
    sa.ForeignKeyConstraint(['id_m'], ['messages.id_m'], ),
    sa.PrimaryKeyConstraint('id_m', 'id_dt')
    )
    op.create_table('message_versions',
    sa.Column('id_m', mysql.BIGINT().with_variant(sa.Integer(), 'sqlite'), nullable=False),
    sa.Column('id_sw', sa.Integer(), nullable=False),
    sa.Column('clean_message', mysql.TEXT(), nullable=True),
    sa.Column('embedding', sa.JSON(), nullable=True),
    sa.ForeignKeyConstraint(['id_m'], ['messages.id_m'], ),
    sa.ForeignKeyConstraint(['id_sw'], ['stop_words.id_sw'], ),
    sa.PrimaryKeyConstraint('id_m', 'id_sw')
    )


def downgrade() -> None:
    """Borra el esquema completo."""
    op.drop_table('message_versions')
    op.drop_table('message_dt')
    op.drop_table('thread_dt')
    op.drop_table('messages')
    op.drop_table('thread')
    # Sin drop_index antes: ix_dynamic_topics_run sostiene la FK de id_r (MariaDB
    # descartó el índice implícito de la FK al crearlo) y no se deja borrar suelto.
    # drop_table se lo lleva con la tabla.
    op.drop_table('dynamic_topics')
    op.drop_table('schedule')
    op.drop_table('run')
    op.drop_table('forum')
    op.drop_table('user')
    op.drop_table('stop_words')
    op.drop_table('social_media')
