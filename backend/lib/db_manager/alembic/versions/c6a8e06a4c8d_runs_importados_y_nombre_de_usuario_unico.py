"""runs importados y nombre de usuario unico

Dos cambios para poder compartir un run entre bases:

- `imported_run`: la ficha de un run de otra persona (con qué se hizo y qué
  dieron sus evaluaciones). No tiene claves foráneas: quien importa no tiene el
  pipeline, la instancia ni los tópicos del original, así que todo viaja en el
  JSON `ficha_ir`. La restricción única es la identidad del run en su base de
  origen, para que reimportar pise en vez de duplicar.
- `user.name_u` pasa a ser único. El usuario de cada base sale del `USUARIO` del
  .env y se busca por nombre al crear un run.

Si `user` tiene nombres repetidos, la restricción única no se puede crear. La
migración lo revisa antes de tocar nada y corta con los nombres en el mensaje,
en vez de dejar `imported_run` creada y fallar después: en MariaDB el DDL no
entra en la transacción y no se deshace solo.

Revision ID: c6a8e06a4c8d
Revises: bc23cbb9da62
Create Date: 2026-10-03 16:20:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'c6a8e06a4c8d'
down_revision: Union[str, Sequence[str], None] = 'bc23cbb9da62'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Crea `imported_run` y hace único `user.name_u`."""
    repetidos = op.get_bind().execute(sa.text(
        "SELECT name_u FROM `user` GROUP BY name_u HAVING COUNT(*) > 1"
    )).scalars().all()
    if repetidos:
        raise RuntimeError(
            "La tabla `user` tiene nombres repetidos y `name_u` pasa a ser único: "
            f"{', '.join(repetidos)}. Unificalos a mano (y los `run.id_u` que "
            "apunten a los duplicados) antes de migrar."
        )

    op.create_table(
        "imported_run",
        sa.Column("id_ir", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("author_ir", sa.String(length=100), nullable=False),
        sa.Column("origin_id_r_ir", sa.Integer(), nullable=False),
        sa.Column("origin_date_ir", sa.TIMESTAMP(), nullable=False),
        sa.Column("model_ir", sa.String(length=100), nullable=True),
        sa.Column("desc_ir", sa.String(length=500), nullable=True),
        sa.Column("date_ir", sa.TIMESTAMP(), nullable=False),
        sa.Column("ficha_ir", sa.JSON(), nullable=False),
        sa.PrimaryKeyConstraint("id_ir"),
        sa.UniqueConstraint("author_ir", "origin_id_r_ir", "origin_date_ir",
                            name="uq_imported_run_origin"),
    )
    op.create_unique_constraint("uq_user_name_u", "user", ["name_u"])


def downgrade() -> None:
    """Vuelve al esquema anterior. Se pierden las fichas importadas: son copias
    y se pueden volver a importar del archivo, pero en la base no queda nada."""
    op.drop_constraint("uq_user_name_u", "user", type_="unique")
    op.drop_table("imported_run")
