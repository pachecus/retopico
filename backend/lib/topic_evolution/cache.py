"""
Lo leído de cada run terminado, en memoria
==========================================
Analizar una serie es casi todo leer: con 52 ventanas semanales, de unos 25 s,
18 son traer de la base los tópicos y los mensajes de cada run (medido en
noviembre de 2026). Cambiar el umbral o el método y volver a analizar leía todo
de nuevo. Acá queda lo leído de cada run, para el análisis siguiente.

Solo se guarda lo de un run en FINISHED, y la clave lleva todo lo que entra en lo
leído: el run, su instancia y cuántas asignaciones tiene. Un run terminado no
cambia sus tópicos, pero puede perder mensajes (la recolección borra los que la
fuente ya no tiene, y con ellos sus asignaciones): por eso la cuenta va en la
clave, y si cambió se vuelve a leer. No hay tiempo de vencimiento ni atraso: lo
que sale es lo mismo que se leería de la base.

Lo guardado no se entrega nunca: se entrega una copia. El análisis marca los
tópicos en el lugar (`sin_contenido`, `centroide`), y lo marcado en un análisis
no puede pasar al siguiente.

Guarda a lo sumo `MAXIMO` runs, el máximo de ventanas de una serie, y descarta el
que hace más que no se usa.
"""

from __future__ import annotations

import copy
import json
from collections import OrderedDict
from dataclasses import replace
from threading import Lock
from typing import Any, Hashable

from ..dominio.estados import FINISHED
from .tipos import Ventana

MAXIMO = 60


class _Guardados:
    def __init__(self, maximo: int):
        self.maximo = maximo
        self._datos: OrderedDict[Hashable, Any] = OrderedDict()
        self._lock = Lock()

    def tomar(self, clave):
        with self._lock:
            if clave not in self._datos:
                return None
            self._datos.move_to_end(clave)
            return self._datos[clave]

    def poner(self, clave, valor) -> None:
        with self._lock:
            self._datos[clave] = valor
            self._datos.move_to_end(clave)
            while len(self._datos) > self.maximo:
                self._datos.popitem(last=False)

    def vaciar(self) -> None:
        with self._lock:
            self._datos.clear()

    def __len__(self) -> int:
        return len(self._datos)


VENTANAS = _Guardados(MAXIMO)
FUENTES = _Guardados(MAXIMO)


def vaciar() -> None:
    VENTANAS.vaciar()
    FUENTES.vaciar()


def clave_de(session, run, con_mensajes: bool):
    """La clave de lo leído de `run`, o None si no se guarda (no está en FINISHED)."""
    from lib.db_manager import crud

    if run.status_r != FINISHED:
        return None
    instancia = run.model_instance_1
    modelo = instancia.model_1 if instancia is not None else None
    return (
        run.id_r, con_mensajes, run.date_r,
        json.dumps(run.params_r, sort_keys=True, default=str),
        run.id_mi,
        instancia.name_mi if instancia is not None else None,
        instancia.id_mdl if instancia is not None else None,
        json.dumps(instancia.params_mi if instancia is not None else None, sort_keys=True, default=str),
        modelo.name_mdl if modelo is not None else None,
        crud.contar_asignaciones(session, run.id_r),
    )


def copia_de_ventana(ventana: Ventana) -> Ventana:
    """Una copia que se puede marcar sin tocar la original. Los mensajes de cada
    tópico son un `frozenset` y se comparten."""
    return replace(
        ventana,
        topicos=[replace(t, palabras=dict(t.palabras)) for t in ventana.topicos],
        meta=copy.deepcopy(ventana.meta),
    )


def copia_de_fuentes(filas: list[dict]) -> list[dict]:
    return [dict(f) for f in filas]
