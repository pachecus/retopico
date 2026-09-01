"""tabla config con el piso del corpus

Parámetros globales en clave/valor. Entra con las dos claves que definen qué
recolectan los scrapers: el piso del corpus y cuándo se movió por última vez.
Qué hace cada una lo dice su propio `desc_cfg`.

Revision ID: a4c4808c84f4
Revises: 24464da58592
Create Date: 2026-08-30 21:02:11.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'a4c4808c84f4'
down_revision: Union[str, Sequence[str], None] = '24464da58592'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Crea `config` y siembra las dos claves que usa el scraping."""
    config = op.create_table(
        "config",
        sa.Column("key_cfg", sa.String(length=50), nullable=False),
        sa.Column("value_cfg", sa.String(length=200), nullable=False),
        sa.Column("desc_cfg", sa.String(length=500), nullable=True),
        sa.PrimaryKeyConstraint("key_cfg"),
    )

    # Se siembra en la misma migración a propósito: un scraper que arranque sin
    # estas filas no tiene piso, y "sin piso" no tiene un default sensato. Mejor
    # que la tabla nunca exista vacía.
    op.bulk_insert(config, [
        {
            "key_cfg": "anio_inicio_scraping",
            "value_cfg": "2026",
            "desc_cfg": (
                "Piso del corpus, para todas las redes. Se recolectan mensajes "
                "desde el 1 de enero de este año a las 00:00 hora uruguaya, o "
                "sea date_m >= AAAA-01-01 03:00:00 UTC. Solo desciende."
            ),
        },
        {
            "key_cfg": "piso_cambiado_en",
            "value_cfg": "2026-08-30T21:00:00",
            "desc_cfg": (
                "Cuándo se movió el piso por última vez, ISO 8601. Un "
                "foro o item cuenta como completo sólo si su marca es "
                "posterior a esta fecha. Al bajar el año se estampa de nuevo."
            ),
        },
    ])


def downgrade() -> None:
    """Borra la tabla entera, semillas incluidas.

    No hay nada que preservar: son parámetros de configuración, no datos del
    corpus, y quedan reescritos en el upgrade siguiente.
    """
    op.drop_table("config")
