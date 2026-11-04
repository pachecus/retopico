"""Las migraciones de Alembic: que suban y bajen sin errores, también con datos.

Corren contra `db_migraciones`, una base aparte, vacía y en memoria (ver
docker-compose.test.yml), nunca contra la de prueba: bajar la primera migración
borra el esquema entero. Alembic corre como en el README (`alembic upgrade
head`), en otro proceso, con la conexión apuntada a esa base.

Cada migración se prueba sola, desde una base vacía: MariaDB no deshace un DDL
que falla a mitad de camino, así que un downgrade roto deja el esquema a medias y
falsearía lo que se mida después.
"""

import os
import re
import subprocess
from collections import Counter
from datetime import datetime, time
from pathlib import Path

import pytest
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import Session

pytestmark = [pytest.mark.migraciones, pytest.mark.lento]

DB_MANAGER = Path(__file__).resolve().parents[2] / "lib" / "db_manager"
BASE = {"DB_HOST": "db_migraciones", "DB_PORT": "3306", "DB_NAME": "migraciones_test",
        "DB_USER": "tests", "DB_PASSWORD": "tests"}
URL = "mysql+pymysql://tests:tests@db_migraciones:3306/migraciones_test"


def _cadena():
    """Las revisiones de la más vieja a la más nueva, leídas de los archivos."""
    padres = {}
    for archivo in (DB_MANAGER / "alembic" / "versions").glob("*.py"):
        contenido = archivo.read_text(encoding="utf-8")
        revision = re.search(r"^revision: str = '(\w+)'", contenido, re.M).group(1)
        padre = re.search(r"^down_revision: .* = (?:'(\w+)'|None)", contenido, re.M).group(1)
        padres[revision] = padre
    hijos = {padre: revision for revision, padre in padres.items()}
    cadena, actual = [], hijos.get(None)
    while actual:
        cadena.append(actual)
        actual = hijos.get(actual)
    return cadena


REVISIONES = _cadena()


def alembic(*args):
    """`alembic <args>` contra la base de migraciones. Devuelve la salida."""
    proceso = subprocess.run(["alembic", *args], cwd=DB_MANAGER, env={**os.environ, **BASE},
                             capture_output=True, text=True, timeout=600)
    salida = proceso.stdout + proceso.stderr
    assert proceso.returncode == 0, f"alembic {' '.join(args)} falló:\n{salida[-1500:]}"
    return salida


def tablas():
    with create_engine(URL).connect() as conexion:
        return set(inspect(conexion).get_table_names()) - {"alembic_version"}


def actual():
    with create_engine(URL).connect() as conexion:
        return conexion.execute(text("SELECT version_num FROM alembic_version")).scalar()


@pytest.fixture
def base_vacia():
    """Borra todo lo que haya en la base de migraciones (es descartable)."""
    with create_engine(URL).begin() as conexion:
        conexion.execute(text("SET FOREIGN_KEY_CHECKS = 0"))
        for tabla in inspect(conexion).get_table_names():
            conexion.execute(text(f"DROP TABLE `{tabla}`"))
        conexion.execute(text("SET FOREIGN_KEY_CHECKS = 1"))


def test_hay_una_sola_punta():
    assert len([linea for linea in alembic("heads").splitlines() if linea.strip()]) == 1
    assert len(REVISIONES) == len(list((DB_MANAGER / "alembic" / "versions").glob("*.py")))


def test_sube_desde_cero_hasta_la_ultima(base_vacia):
    alembic("upgrade", "head")
    assert actual() == REVISIONES[-1]
    assert {"messages", "thread", "forum", "run", "evaluation", "snapshot"} <= tablas()


def test_el_esquema_coincide_con_los_modelos(base_vacia):
    """`alembic check`: no queda nada en models.py sin su migración."""
    alembic("upgrade", "head")
    assert "No new upgrade operations detected" in alembic("check")


def test_bajar_todo_y_volver_a_subir_deja_el_mismo_esquema(base_vacia):
    """Los downgrades que sacan una FK para borrar el índice que la sostenía la
    vuelven a crear: subiendo de nuevo, el esquema tiene que coincidir con
    models.py igual que la primera vez."""
    alembic("upgrade", "head")
    alembic("downgrade", "base")
    assert tablas() == set()
    alembic("upgrade", "head")
    assert "No new upgrade operations detected" in alembic("check")


@pytest.mark.parametrize("revision", REVISIONES)
def test_cada_migracion_baja_y_vuelve_a_subir(base_vacia, revision):
    alembic("upgrade", revision)
    alembic("downgrade", "-1")
    indice = REVISIONES.index(revision)
    if indice == 0:
        assert tablas() == set()  # la primera borra el esquema entero
    else:
        assert actual() == REVISIONES[indice - 1]
    alembic("upgrade", revision)
    assert actual() == revision


def _cargar_datos():
    """Una fila en cada tabla importante, con las mismas funciones que usa el
    sistema: varias migraciones sólo fallan cuando hay filas."""
    from lib.db_manager import crud
    from lib.db_manager.models import EvaluationMethod, SocialMedia

    with Session(create_engine(URL)) as s:
        red = SocialMedia(name_sm="Reddit")
        s.add(red)
        s.add_all([EvaluationMethod(name_em="topic_diversity"), EvaluationMethod(name_em="source_flow")])
        s.flush()
        id_f = crud.crear_foro(s, red.id_sm, "uruguay", "r/uruguay").id_f
        id_t = crud.crear_hilo(s, id_f, "t1", "Un hilo", datetime(2026, 3, 1))
        ventana = crud.ventana_del_corpus(s)
        cuando = ventana[0].replace(month=3)
        crud.insertar_mensajes(s, id_t, [("hola che", cuando), ("gol de uruguay", cuando)], Counter(), ventana)
        crud.crear_snapshot(s, "corte")
        id_p = crud.crear_modulo_preprocesamiento(s, "Identidad", "1.0.0", params_p={"modulo": "identity"}).id_p
        id_pp = crud.crear_pipeline(s, "pipeline").id_pp
        crud.reemplazar_secuencia_pipeline(s, id_pp, [id_p])
        ids_m = [r[0] for r in s.execute(text("SELECT id_m FROM messages")).all()]
        crud.guardar_versiones_mensajes(s, id_pp, [(i, "texto limpio") for i in ids_m])
        id_mdl = crud.crear_modelo(s, "LDA", "", {"type": "object", "properties": {}}).id_mdl
        id_mi = crud.crear_model_instance(s, id_mdl, "lda", {"num_topics": 2}).id_mi
        id_u = crud.get_or_create_user(s, "tests").id_u
        id_r = crud.crear_run(s, id_pp, id_mi=id_mi, id_u=id_u, is_training_r=True).id_r
        crud.guardar_resultado_modelo(s, id_r, [{"topic_id": 0, "words": [("gol", 0.5)]}],
                                      [(i, 0, 0.9) for i in ids_m])
        crud.cerrar_run(s, id_r, "FINISHED")  # encola las evaluaciones
        crud.crear_schedule(s, red.id_sm, "reddit", True, time(3, 0))
        s.commit()


# El paso al esquema del DER. Su downgrade pierde datos a propósito (no hay dónde
# guardar los modelos: ver su docstring) y su upgrade asume `run` vacía, como lo
# estaba cuando se escribió. Con runs cargados, se baja hasta acá y se vuelve.
ESQUEMA_DER = "3831bfb95f5a"


def _bajar_de_a_una_hasta(revision):
    while actual() != revision:
        alembic("downgrade", "-1")


def test_con_datos_baja_hasta_el_der_y_vuelve_sin_perder_mensajes(base_vacia):
    alembic("upgrade", "head")
    _cargar_datos()
    _bajar_de_a_una_hasta(ESQUEMA_DER)
    alembic("upgrade", "head")
    assert actual() == REVISIONES[-1]
    with create_engine(URL).connect() as conexion:
        assert conexion.execute(text("SELECT COUNT(*) FROM messages")).scalar() == 2
        assert conexion.execute(text("SELECT COUNT(*) FROM run")).scalar() == 1


def test_con_datos_baja_hasta_la_primera_sin_errores(base_vacia):
    alembic("upgrade", "head")
    _cargar_datos()
    _bajar_de_a_una_hasta(REVISIONES[0])
    alembic("downgrade", "base")
    assert tablas() == set()
