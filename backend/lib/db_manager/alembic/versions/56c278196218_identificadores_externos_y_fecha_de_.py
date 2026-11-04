"""identificadores externos y fecha de publicación

Separa con qué se consulta a la fuente de cómo se muestra, en los dos niveles.
Hoy foro y thread se buscan por nombre, y el nombre lo controla quien publica:
si algo se renombra, la corrida siguiente crea una fila nueva y vuelve a bajar
todo adentro. Los índices van UNIQUE para que el duplicado sea imposible y no
solo detectable.

`date_t` no la necesita la recolección: entra porque las fuentes la dan gratis y
después no se recupera sin recorrer los catálogos enteros.

El backfill de los handles de YouTube no va acá: se hace junto con el corte de
datos, que es cuando se sabe qué handle corresponde a cada título.

Revision ID: 56c278196218
Revises: a4c4808c84f4
Create Date: 2026-08-30 21:02:14.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '56c278196218'
down_revision: Union[str, Sequence[str], None] = 'a4c4808c84f4'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Agrega los identificadores externos y la fecha de publicación."""
    op.add_column("forum", sa.Column("external_id_f", sa.String(length=200), nullable=True))
    op.add_column("thread", sa.Column("external_id_t", sa.String(length=200), nullable=True))
    op.add_column("thread", sa.Column("date_t", sa.TIMESTAMP(), nullable=True))

    # El video_id ya está adentro de name_t, con el formato "título (VIDEOID)".
    # Se extrae en vez de dejarlo NULL para no perder la correspondencia con lo
    # que ya hay. Verificado antes de escribir esto: 0 duplicados entre los 2778
    # threads de YouTube.
    op.execute("""
        UPDATE thread t JOIN forum f ON f.id_f = t.id_f
           SET t.external_id_t = SUBSTRING_INDEX(
                                   SUBSTRING_INDEX(t.name_t, '(', -1), ')', 1)
         WHERE f.id_sm = 4
           AND t.name_t LIKE '%(%)'
    """)

    # Los índices van DESPUÉS del backfill a propósito. El DDL de MariaDB no es
    # transaccional, así que si hubiera duplicados conviene que falle al crear
    # el índice —con los datos ya escritos y revisables— y no a mitad de un
    # UPDATE contra una constraint recién puesta. La creación del índice hace de
    # validación del backfill.
    op.create_unique_constraint("ux_forum_externo", "forum", ["id_sm", "external_id_f"])
    op.create_unique_constraint("ux_thread_externo", "thread", ["id_f", "external_id_t"])


def _sacar_unique_bajo_una_fk(tabla: str, unique: str, columna: str, referida: str) -> None:
    """Saca un UNIQUE que sostiene la FK de `columna`.

    Al crear el UNIQUE, MariaDB descartó en silencio el índice implícito de la FK
    —el nuevo empieza por la misma columna y le sirve—, y ahora no deja borrarlo
    suelto. Se saca la FK, se borra el UNIQUE y se vuelve a crear la FK igual que
    estaba: MariaDB le arma de nuevo su índice implícito. El nombre y las opciones
    de la FK se leen de la base porque el esquema inicial las creó sin nombre.
    """
    fk = next(f for f in sa.inspect(op.get_bind()).get_foreign_keys(tabla)
              if f["constrained_columns"] == [columna])
    op.drop_constraint(fk["name"], tabla, type_="foreignkey")
    op.drop_constraint(unique, tabla, type_="unique")
    op.create_foreign_key(fk["name"], tabla, referida, [columna], fk["referred_columns"],
                          **(fk.get("options") or {}))


def downgrade() -> None:
    """Saca las constraints antes que las columnas: MariaDB no deja dropear una
    columna que participa de un índice."""
    _sacar_unique_bajo_una_fk("thread", "ux_thread_externo", "id_f", "forum")
    _sacar_unique_bajo_una_fk("forum", "ux_forum_externo", "id_sm", "social_media")

    op.drop_column("thread", "date_t")
    op.drop_column("thread", "external_id_t")
    op.drop_column("forum", "external_id_f")
