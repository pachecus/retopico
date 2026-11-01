"""
Ventanas de una serie
=====================
Una serie cubre un período con ventanas de `largo` días que avanzan de a
`largo - superposicion` días. Con `superposicion = 0` las ventanas son contiguas;
con la mitad del largo (por ejemplo 6 días con 3 de superposición) cada día cae en
dos ventanas, y un tema que cruza el borde de una siempre queda entero en otra.

La superposición da continuidad, pero también la infla: dos ventanas que comparten
la mitad de los mensajes se parecen en parte por eso. Para medir cuánto, la serie
se analiza también salteando ventanas hasta que no se pisen
(`salto_sin_superposicion`): con 6/3, las ventanas 0, 2, 4… por un lado y las 1,
3, 5… por otro. No hace falta entrenar nada más.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from math import ceil
from typing import Sequence

from .tipos import Ventana


def generar_ventanas(inicio: date, fin: date, largo: int, superposicion: int) -> list[tuple[date, date]]:
    """Las ventanas `(desde, hasta)`, con las dos puntas incluidas, que entran
    enteras entre `inicio` y `fin`. Una última ventana que no llega a completarse se
    descarta: sería más chica que las demás y encontraría menos tópicos.

    Raises:
        ValueError: Si el largo no es positivo, la superposición no está entre 0 y
            `largo - 1`, o el período es más corto que una ventana.
    """
    if largo < 1:
        raise ValueError(f"El largo de la ventana tiene que ser de al menos 1 día, no {largo}.")
    if not 0 <= superposicion < largo:
        raise ValueError(
            f"La superposición tiene que estar entre 0 y {largo - 1} días (menos que el largo), no {superposicion}."
        )
    if fin < inicio:
        raise ValueError("La fecha de fin es anterior a la de inicio.")

    paso = largo - superposicion
    ventanas = []
    desde = inicio
    while (hasta := desde + timedelta(days=largo - 1)) <= fin:
        ventanas.append((desde, hasta))
        desde += timedelta(days=paso)
    if not ventanas:
        raise ValueError(
            f"Del {inicio} al {fin} hay {(fin - inicio).days + 1} días: no entra ni una ventana de {largo}."
        )
    return ventanas


def salto_sin_superposicion(largo: int, paso: int) -> int:
    """Cada cuántas ventanas hay que tomar una para que no se pisen: el menor `m`
    con `m · paso ≥ largo`. Es 1 si ya no se pisan."""
    return max(1, ceil(largo / paso))


@dataclass(frozen=True)
class Geometria:
    """Cómo están dispuestas las ventanas de una serie, sacado de sus fechas."""

    largo: int  # días de cada ventana
    paso: int  # días entre el inicio de una ventana y el de la siguiente
    regular: bool  # todas tienen el mismo largo y el mismo paso

    @property
    def superposicion(self) -> int:
        return max(0, self.largo - self.paso)

    @property
    def salto(self) -> int:
        return salto_sin_superposicion(self.largo, self.paso)


def _fecha(valor) -> date | None:
    if isinstance(valor, date):
        return valor
    try:
        return date.fromisoformat(str(valor)[:10]) if valor else None
    except ValueError:
        return None


def geometria(ventanas: Sequence[Ventana]) -> Geometria | None:
    """El largo y el paso de la serie, a partir de `meta["desde"]` y `meta["hasta"]`.

    `None` si a alguna ventana le faltan las fechas o hay menos de dos. Si los
    largos o los pasos no son todos iguales, `regular` es falso y se informan los
    más chicos (el caso más pesimista para decidir si se pisan).
    """
    fechas = [(_fecha(v.meta.get("desde")), _fecha(v.meta.get("hasta"))) for v in ventanas]
    if len(fechas) < 2 or any(d is None or h is None for d, h in fechas):
        return None
    largos = {(h - d).days + 1 for d, h in fechas}
    pasos = {(b[0] - a[0]).days for a, b in zip(fechas, fechas[1:])}
    paso = min(pasos)
    if paso <= 0:
        return None
    return Geometria(largo=max(largos), paso=paso, regular=len(largos) == 1 and len(pasos) == 1)


def dias_entre(ventanas: Sequence[Ventana], primera: int, ultima: int) -> int | None:
    """Cuántos días van del inicio de la ventana `primera` al fin de la `ultima`,
    o `None` si faltan fechas."""
    desde = _fecha(ventanas[primera].meta.get("desde"))
    hasta = _fecha(ventanas[ultima].meta.get("hasta"))
    if desde is None or hasta is None:
        return None
    return (hasta - desde).days + 1
