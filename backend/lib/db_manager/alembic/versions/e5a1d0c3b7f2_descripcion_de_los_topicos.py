"""topicos: descripcion

`dynamic_topics` suma `description_dt`: qué abarca el tópico, en texto libre.
Los modelos LLM la generan y hasta ahora se perdía, porque solo se guardaban el
nombre y las palabras clave. Los demás modelos no la generan y la dejan en NULL,
igual que las filas que ya existen.

Revision ID: e5a1d0c3b7f2
Revises: c6a8e06a4c8d
Create Date: 2026-11-02 00:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import mysql


# revision identifiers, used by Alembic.
revision: str = 'e5a1d0c3b7f2'
down_revision: Union[str, Sequence[str], None] = 'c6a8e06a4c8d'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Suma `description_dt` a `dynamic_topics`, vacía en las filas existentes."""
    op.add_column(
        "dynamic_topics",
        sa.Column("description_dt", mysql.TEXT(), nullable=True),
    )


def downgrade() -> None:
    """Saca `description_dt`: las descripciones guardadas se pierden."""
    op.drop_column("dynamic_topics", "description_dt")
