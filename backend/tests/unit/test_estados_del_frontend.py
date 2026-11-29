"""El frontend tiene su copia de los estados (`frontend/components/estados.py`),
porque no puede importar `lib`. Este test avisa si las dos se separan.

El archivo llega montado en sólo lectura desde `docker-compose.test.yml`.
"""

import pathlib
import runpy

import pytest

from lib.dominio import estados

COPIA = pathlib.Path("/frontend/components/estados.py")


@pytest.fixture(scope="module")
def copia():
    if not COPIA.exists():
        pytest.fail(f"No está {COPIA}: los tests se corren con docker-compose.test.yml, que lo monta.")
    return runpy.run_path(str(COPIA))


@pytest.mark.parametrize("nombre", ["READY", "RUNNING", "FINISHED", "INTERRUPTED", "ERROR"])
def test_cada_estado_es_el_mismo_texto(copia, nombre):
    assert copia[nombre] == getattr(estados, nombre)


def test_son_los_mismos_y_en_el_mismo_orden(copia):
    assert copia["ESTADOS"] == estados.ESTADOS_JOB
