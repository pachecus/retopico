"""topicos: keywords, indice y marca de outlier; baja de embedding_mv

`dynamic_topics` pasa a guardar lo que un modelo sabe de cada tópico y hasta
ahora se tiraba o se perdía:

- `keywords_dt`: las palabras clave con su peso. Antes solo quedaba `name_dt`, las
  palabras unidas por comas y truncadas a 100 caracteres.
- `topic_idx_dt`: el índice del tópico dentro del modelo. Antes el orquestador
  suponía que el i-ésimo `id_dt` insertado era el tópico i, y eso deja de valer
  con modelos que numeran distinto (BERTopic usa -1 para lo que no cae en ningún
  tópico). Con la restricción única `(id_r, topic_idx_dt)` el mapeo es explícito.
- `is_outlier_dt`: una marca informativa. No obliga a nadie a excluir nada.

Además se elimina `message_versions.embedding_mv`. Ningún código la escribió
nunca, y los embeddings van a vivir fuera de la base, como archivos `.npy`
asociados al run que los generó (ver `lib/nlp_processor`).

Las filas que ya existen en `dynamic_topics` reciben un `topic_idx_dt` según su
orden dentro del run, que es exactamente la suposición con la que se guardaron.
Sigue el patrón del README de db_manager para columnas NOT NULL sobre una tabla
con filas: agregar nullable, poblar, recién ahí exigir NOT NULL.

Revision ID: bc23cbb9da62
Revises: b7e41c9d02a5
Create Date: 2026-09-27 00:36:47.555527

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import mysql


# revision identifiers, used by Alembic.
revision: str = 'bc23cbb9da62'
down_revision: Union[str, Sequence[str], None] = 'b7e41c9d02a5'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Suma las columnas de `dynamic_topics` y saca `embedding_mv`."""
    op.add_column(
        "dynamic_topics",
        sa.Column("keywords_dt", sa.JSON(), nullable=True),
    )
    op.add_column(
        "dynamic_topics",
        sa.Column("is_outlier_dt", mysql.BOOLEAN(), nullable=False,
                  server_default=sa.text("0")),
    )
    op.add_column(
        "dynamic_topics",
        sa.Column("topic_idx_dt", sa.Integer(), nullable=True),
    )

    # Los tópicos ya guardados se insertaron en orden, así que su índice es su
    # posición dentro del run. La subconsulta se materializa antes del UPDATE, por
    # eso MariaDB deja actualizar la tabla que está leyendo.
    op.execute(
        "UPDATE dynamic_topics dt "
        "JOIN ("
        "  SELECT id_dt, ROW_NUMBER() OVER (PARTITION BY id_r ORDER BY id_dt) - 1 AS idx "
        "  FROM dynamic_topics"
        ") ordenados ON ordenados.id_dt = dt.id_dt "
        "SET dt.topic_idx_dt = ordenados.idx"
    )

    op.alter_column(
        "dynamic_topics", "topic_idx_dt",
        existing_type=sa.Integer(), nullable=False,
    )
    op.create_unique_constraint(
        "uq_dynamic_topics_run_idx", "dynamic_topics", ["id_r", "topic_idx_dt"]
    )

    op.drop_column("message_versions", "embedding_mv")


def downgrade() -> None:
    """Vuelve al esquema anterior.

    `embedding_mv` vuelve vacía: lo que hubiera guardado no se recupera. En una
    base donde nunca se escribió no se pierde nada, pero conviene mirarla antes
    de bajar (`SELECT COUNT(embedding_mv) FROM message_versions`).

    Lo que sí se pierde al bajar son `keywords_dt`, `topic_idx_dt` e
    `is_outlier_dt` de los tópicos ya guardados.
    """
    op.add_column(
        "message_versions",
        sa.Column("embedding_mv", sa.JSON(), nullable=True),
    )

    # Al subir, la restricción única (id_r, topic_idx_dt) pasó a ser el índice que
    # usa la clave foránea sobre id_r y MariaDB descartó el original. Sin soltar la
    # FK, el DROP falla con el error 1553 ("needed in a foreign key constraint").
    # Se saca la FK, se borra la única y se vuelve a crear la FK igual que estaba:
    # MariaDB le arma de nuevo su índice implícito. No va un índice a mano: quedaría
    # explícito con el mismo nombre que la FK (`ix_dynamic_topics_run`) y el
    # downgrade de 76cb73e91bbf, que crea uno con ese nombre, chocaría con él.
    fk = next(f for f in sa.inspect(op.get_bind()).get_foreign_keys("dynamic_topics")
              if f["constrained_columns"] == ["id_r"])
    op.drop_constraint(fk["name"], "dynamic_topics", type_="foreignkey")
    op.drop_constraint("uq_dynamic_topics_run_idx", "dynamic_topics", type_="unique")
    op.create_foreign_key(fk["name"], "dynamic_topics", "run", ["id_r"], fk["referred_columns"],
                          **(fk.get("options") or {}))
    op.drop_column("dynamic_topics", "topic_idx_dt")
    op.drop_column("dynamic_topics", "is_outlier_dt")
    op.drop_column("dynamic_topics", "keywords_dt")
