"""ventana anual ascendente en vez de piso descendente

Cambia cómo se define el corpus. Antes era un piso que descendía: "todo desde
2026", después "todo desde 2025". Ahora es una ventana de un año que sube: se
recolecta 2019 entero, se congela, se pasa a 2020, y así hasta el presente.

El motivo es que **un año pasado cierra de verdad**: nada nuevo puede fecharse
en 2019, así que "2019 está completo" es una afirmación permanente y
verificable. Con el piso, el año más reciente nunca terminaba de cerrar porque
seguían llegando mensajes, y los snapshots quedaban sobre un corte arbitrario.

Además la ventana permite podar el catálogo: un comentario no puede ser anterior
a su video, así que para 2019 no hace falta abrir ningún video publicado después.

No hay DDL. Sólo cambian las claves de `config`, y va como migración para que el
cambio de significado quede en el historial y no parezca que alguien editó la
tabla a mano.

Revision ID: 80687380337a
Revises: de08b84f3c6a
Create Date: 2026-08-31 20:15:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '80687380337a'
down_revision: Union[str, Sequence[str], None] = 'de08b84f3c6a'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("DELETE FROM config WHERE key_cfg IN "
               "('anio_inicio_scraping', 'piso_cambiado_en')")

    op.execute("""
        INSERT INTO config (key_cfg, value_cfg, desc_cfg) VALUES
        ('anio_en_curso', '2019',
         'El año que se está recolectando ahora. Se recolectan sólo los '
         'mensajes de ese año: date_m >= AAAA-01-01 03:00 UTC y < el mismo '
         'corte del año siguiente. Cuando el año queda cubierto se congela un '
         'snapshot y se pasa al siguiente.'),
        ('anio_inicio_corpus', '2019',
         'Desde qué año arrancó la caminata. Fijo. El corpus va de acá hasta '
         'el final del año en curso, y esa es la regla que se puede verificar '
         'con una consulta.'),
        ('ventana_cambiada_en', '2026-08-31T20:15:00',
         'Cuándo se movió la ventana por última vez. Una marca de completitud '
         'anterior a esta fecha no vale: se hizo sobre otro año. Sin esto, al '
         'pasar de 2019 a 2020 cada item se saltearía porque su señal no '
         'cambió, y el año nuevo no se recolectaría nunca.')
    """)


def downgrade() -> None:
    """Vuelve al piso descendente.

    Toma el año en curso como piso, que es lo único sensato: es hasta donde
    llegó la recolección.
    """
    op.execute("""
        INSERT INTO config (key_cfg, value_cfg, desc_cfg)
        SELECT 'anio_inicio_scraping', value_cfg,
               'Piso del corpus: se recolectan mensajes desde el 1 de enero de '
               'este año a las 00:00 hora uruguaya.'
          FROM (SELECT value_cfg FROM config WHERE key_cfg='anio_en_curso') x
    """)
    op.execute("""
        INSERT INTO config (key_cfg, value_cfg, desc_cfg)
        SELECT 'piso_cambiado_en', value_cfg,
               'Cuándo se movió el piso por última vez.'
          FROM (SELECT value_cfg FROM config WHERE key_cfg='ventana_cambiada_en') x
    """)
    op.execute("DELETE FROM config WHERE key_cfg IN "
               "('anio_en_curso', 'anio_inicio_corpus', 'ventana_cambiada_en')")
