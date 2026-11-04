"""señal de cambio e índice de deduplicación

`external_rev_t` permite saltear los items sin actividad en vez de abrirlos uno
por uno: barrer el catálogo pasa de ~10.000 unidades de cuota a ~400. Es de
texto porque cada fuente reporta distinto —un conteo, una fecha, o nada—.

Comparar las filas propias contra el total de la fuente no sirve: con el corpus
filtrado por fecha de mensaje, las filas son solo las del rango y el total es de
toda la vida del item, así que nunca coincidirían.

El índice compuesto es para deduplicar acotado al rango. Con los índices de
`id_t` y `date_m` sueltos, esa consulta sobre el item más grande recorre sus
203.518 filas para quedarse con las del año vigente.

Revision ID: de08b84f3c6a
Revises: 56c278196218
Create Date: 2026-08-30 21:02:17.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'de08b84f3c6a'
down_revision: Union[str, Sequence[str], None] = '56c278196218'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Agrega la señal de cambio y el índice de deduplicación."""
    op.add_column("thread", sa.Column("external_rev_t", sa.String(length=100), nullable=True))

    # Sobre 12,5 M de filas tarda un rato. Es la única operación pesada de las
    # tres migraciones; las demás son metadata.
    op.create_index("ix_messages_thread_fecha", "messages", ["id_t", "date_m"])


def downgrade() -> None:
    # ix_messages_thread_fecha sostiene la FK messages.id_t: al crearlo, MariaDB
    # descartó en silencio el índice implícito de la FK (el nuevo empieza por id_t
    # y le sirve) y ahora no deja borrarlo suelto. Se saca la FK, se borra el
    # índice y se vuelve a crear la FK igual que estaba, que recupera su índice
    # implícito. El nombre se lee de la base: el esquema inicial la creó sin él.
    fk = next(f for f in sa.inspect(op.get_bind()).get_foreign_keys("messages")
              if f["constrained_columns"] == ["id_t"])
    op.drop_constraint(fk["name"], "messages", type_="foreignkey")
    op.drop_index("ix_messages_thread_fecha", table_name="messages")
    op.create_foreign_key(fk["name"], "messages", "thread", ["id_t"], fk["referred_columns"],
                          **(fk.get("options") or {}))
    op.drop_column("thread", "external_rev_t")
