"""El alcance de un run: qué mensajes le tocan."""

from datetime import date, datetime, time

from ...dominio import params_run
from ..models import Message, Run
from .mensajes_lectura import (
    _filtrar_por_foros, _filtrar_por_idioma, _filtrar_por_probabilidad,
)


class AlcanceDeRun:
    """Los cinco filtros que deciden qué mensajes entran en un run: el snapshot
    (`run.id_ss`) y, de `params_r`, las fechas, los idiomas, la confianza de la
    detección de idioma y los foros. Todos son opcionales, y un run sin ninguno
    corre contra todo el corpus.

    Es el único lugar que lee esos filtros del run. Se usa de dos maneras, que
    tienen que dar los mismos mensajes:

    - `aplicar(query)`: sobre una consulta que ya parte de `messages`. Es lo que
      usan `mensajes_para_run` y `mensajes_limpios_para_run`, o sea el
      orquestador local.
    - `filtros()`: los mismos filtros como argumentos con nombre, para las
      funciones que arman su propia consulta (`cobertura_preprocesamiento`,
      `contar_ids_en_alcance`, `exportar_mensajes_filtrados`). Es lo que usa la
      API para el CSV del cluster y para los conteos.

    Nada se lee al construirlo: cada filtro se resuelve cuando se lo pide.
    """

    def __init__(self, run: Run):
        self.run = run

    @property
    def _params(self) -> dict:
        return params_run.params_de(self.run)

    @property
    def id_ss(self):
        """El snapshot dice qué había cargado: corta por `id_m` (orden de inserción)."""
        return self.run.id_ss

    @property
    def fecha_inicio(self) -> date | None:
        """Primer día que entra. En `params_r` es un string 'YYYY-MM-DD'."""
        valor = params_run.fecha_inicio(self._params)
        return date.fromisoformat(valor) if valor else None

    @property
    def fecha_fin(self) -> date | None:
        """Último día que entra. En `params_r` es un string 'YYYY-MM-DD'."""
        valor = params_run.fecha_fin(self._params)
        return date.fromisoformat(valor) if valor else None

    @property
    def idiomas(self):
        """Lista de idiomas, que puede traer `IDIOMA_SIN_DETECTAR`. La lista vacía
        es lo mismo que no filtrar."""
        return params_run.idiomas(self._params) or None

    @property
    def prob_min(self):
        return params_run.prob_min(self._params)

    @property
    def prob_max(self):
        return params_run.prob_max(self._params)

    @property
    def foros(self):
        """Lista de `id_f` que entran. Sin la clave entran todos, que es como
        corren los runs anteriores a este filtro; la lista vacía no deja pasar
        nada."""
        return params_run.foros(self._params)

    def filtros(self) -> dict:
        """El alcance como argumentos con nombre: `id_ss`, `fecha_inicio`,
        `fecha_fin`, `idiomas`, `prob_min`, `prob_max` y `foros`, con None en lo
        que el run no filtra."""
        return {
            "id_ss": self.id_ss,
            "fecha_inicio": self.fecha_inicio,
            "fecha_fin": self.fecha_fin,
            "idiomas": self.idiomas,
            "prob_min": self.prob_min,
            "prob_max": self.prob_max,
            "foros": self.foros,
        }

    def aplicar(self, query):
        """Acota al alcance del run una consulta sobre `messages`.

        Las fechas se llevan a límites de día -00:00:00 y 23:59:59.999999- antes
        de comparar contra `date_m`, mismo criterio que
        `_query_mensajes_filtrados`. Sin esto, la fecha de fin comparaba un
        DATETIME contra la fecha pelada (medianoche) y descartaba casi todos los
        mensajes del último día del rango.
        """
        if self.id_ss is not None:
            query = query.filter(Message.id_m <= self.run.snapshot_1.max_id_m_ss)

        fecha_inicio = self.fecha_inicio
        if fecha_inicio is not None:
            query = query.filter(Message.date_m >= datetime.combine(fecha_inicio, time.min))
        fecha_fin = self.fecha_fin
        if fecha_fin is not None:
            query = query.filter(Message.date_m <= datetime.combine(fecha_fin, time.max))

        query = _filtrar_por_idioma(query, self.idiomas)
        query = _filtrar_por_probabilidad(query, self.prob_min, self.prob_max)
        return _filtrar_por_foros(query, self.foros)
