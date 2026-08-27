"""id_sm deja de ser unica en schedule

Habilita varios schedules por red social: distintos horarios, o distintos
`service_s` sobre la misma red.

Revision ID: 24464da58592
Revises: 011e48626552
Create Date: 2026-08-25 21:05:12.059211

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '24464da58592'
down_revision: Union[str, Sequence[str], None] = '011e48626552'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Una red social pasa a poder tener varios schedules."""
    # El UNIQUE era el unico indice sobre id_sm y la FK a social_media lo
    # necesita, asi que un DROP INDEX a secas falla con el error 1553. Se crea el
    # reemplazo y se dropea el viejo en un solo ALTER.
    op.execute(
        "ALTER TABLE schedule "
        "ADD INDEX ix_schedule_id_sm (id_sm), "
        "DROP INDEX id_sm"
    )


def downgrade() -> None:
    """Vuelve a un schedule por red social.

    Falla si para entonces alguna red tiene mas de uno, y esta bien que falle:
    no se puede restaurar la unicidad con duplicados sin decidir cual se borra.
    """
    op.execute(
        "ALTER TABLE schedule "
        "ADD UNIQUE INDEX id_sm (id_sm), "
        "DROP INDEX ix_schedule_id_sm"
    )
