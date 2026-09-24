"""retirar una red social sin perder lo que aportó

`enabled_sm` en False es una red **retirada**: se dejó de recolectar, pero sus
mensajes siguen siendo corpus. Sin esto, una red que nadie recolecta deja sus
foros `pendientes` para siempre en `cobertura_de_la_ventana`, y el avance de año
queda trabado — es lo que pasó con X y sus 12 de 48 foros sin terminar 2019.

Por qué una columna y no `external_id_f = NULL` en cada foro: ver el docstring
de `SocialMedia` en `models.py`.

Operación de metadata: `social_media` tiene siete filas.

Revision ID: b7e41c9d02a5
Revises: 9c7a00023fbf
Create Date: 2026-09-23 10:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import mysql


# revision identifiers, used by Alembic.
revision: str = 'b7e41c9d02a5'
down_revision: Union[str, Sequence[str], None] = '9c7a00023fbf'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Agrega la marca de red retirada. Todas las redes nacen habilitadas."""
    op.add_column(
        "social_media",
        sa.Column("enabled_sm", mysql.BOOLEAN(), nullable=False,
                  server_default=sa.text("1")),
    )


def downgrade() -> None:
    """Se pierde qué redes estaban retiradas: al volver, todas se recolectan.

    Conviene mirar la columna antes de bajar, porque después no queda registro
    en ningún lado de cuáles estaban paradas.
    """
    op.drop_column("social_media", "enabled_sm")
