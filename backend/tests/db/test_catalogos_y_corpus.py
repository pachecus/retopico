"""La base de prueba: que el corpus esté completo y que los catálogos que cargan
los README coincidan con lo que existe en código.

Si alguien agrega un paso, un modelo o un método y se olvida de su fila (o la
fila apunta a algo que no existe), estos tests lo marcan.
"""

import pytest

from lib.db_manager import crud
from lib.db_manager.models import EvaluationMethod, Model, Preprocessing

pytestmark = pytest.mark.db


def test_el_snapshot_2019_esta_completo(session, snapshot_2019):
    esperados, presentes = crud.verificar_snapshot(session, snapshot_2019.id_ss)
    assert esperados == snapshot_2019.msg_qtty_ss
    assert presentes == esperados


def test_todos_los_mensajes_son_de_2019(session, snapshot_2019):
    from sqlalchemy import func

    from lib.db_manager.models import Message

    desde, hasta = session.query(func.min(Message.date_m), func.max(Message.date_m)).one()
    # Las fechas se guardan en UTC: el 1/1/2020 a las 02:59 UTC es 2019 en Uruguay.
    assert desde.year == 2019
    assert (hasta.year, hasta.month, hasta.day) <= (2020, 1, 1)


def test_cada_paso_del_catalogo_apunta_a_un_modulo_de_codigo(session):
    from lib.preprocessing.steps import available

    sin_codigo = [
        (p.id_p, p.name_p, (p.params_p or {}).get("modulo"))
        for p in session.query(Preprocessing).all()
        if (p.params_p or {}).get("modulo") not in available()
    ]
    assert not sin_codigo


def test_cada_paso_del_catalogo_corre_con_sus_params(session):
    """Los params de cada fila son válidos para su paso: fallaría en el primer mensaje."""
    from pathlib import Path

    from lib.preprocessing.steps import get

    hardware = Path(__file__).resolve().parents[2] / "lib" / "preprocessing" / "hardware"
    for paso in session.query(Preprocessing).all():
        params = paso.params_p or {}
        if "archivo" in params and not (hardware / params["archivo"]).is_file():
            continue  # hardware/ no se versiona
        get(params["modulo"])("Hola!! Probando 20/09/2026 😀 jajaja xq", params)


def test_cada_modelo_del_catalogo_tiene_implementacion(session):
    from lib.nlp_processor.models.registro import MODELOS

    nombres = {m.name_mdl.strip().lower() for m in session.query(Model).all()}
    assert nombres == set(MODELOS)


def test_los_metodos_de_evaluacion_coinciden_con_el_codigo(session):
    from lib.evaluation.methods import available

    assert {m.name_em for m in session.query(EvaluationMethod).all()} == set(available())


def test_mensajes_para_run_respeta_snapshot_y_fechas(session, snapshot_2019):
    from lib.db_manager.models import Run

    run = Run(id_pp=1, id_ss=snapshot_2019.id_ss,
              params_r={"fecha_inicio": "2019-06-01", "fecha_fin": "2019-06-01"})
    run.snapshot_1 = snapshot_2019
    mensajes = crud.mensajes_para_run(session, run).limit(200).all()

    assert mensajes, "no hay mensajes el 1/6/2019"
    assert all(m.id_m <= snapshot_2019.max_id_m_ss for m in mensajes)
    assert all(m.date_m.date().isoformat() == "2019-06-01" for m in mensajes)
    assert [m.id_m for m in mensajes] == sorted(m.id_m for m in mensajes)


def test_upsert_del_corpus_es_idempotente(session):
    """Reimportar una fila que ya está no duplica nada (es lo que hace seguro a corpus_io)."""
    from lib.db_manager.models import SocialMedia

    antes = session.query(SocialMedia).count()
    fila = session.query(SocialMedia).first()
    crud.upsert_filas(session, SocialMedia, [{c.name: getattr(fila, c.name)
                                             for c in SocialMedia.__table__.columns}])
    assert session.query(SocialMedia).count() == antes
