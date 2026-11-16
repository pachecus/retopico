"""`crud`: estadísticas con filtros, la ventana del corpus, las fichas y los casos borde.

Lo que escribe no se commitea: la fixture `session` lo descarta al terminar.
"""

from datetime import datetime, time, timedelta

import pytest

from conftest import nombre_unico
from lib.db_manager import crud
from lib.db_manager.models import Config, DynamicTopic, Evaluation, Run

pytestmark = pytest.mark.db


def parchear_dentro_de_crud(monkeypatch, nombre, valor):
    """Reemplaza `nombre` para las funciones de `crud` que lo llaman por dentro.

    Parchear `crud.<nombre>` alcanza a quien lo pide desde afuera; una función de
    `crud` usa el nombre que tiene a mano en su propio módulo, así que se reemplaza
    en cada módulo de `crud` que lo tenga."""
    import sys

    for ruta, modulo in list(sys.modules.items()):
        if (ruta == crud.__name__ or ruta.startswith(crud.__name__ + ".")) and hasattr(modulo, nombre):
            monkeypatch.setattr(modulo, nombre, valor)


class SinFilas:
    """Una sesión sobre una tabla vacía: lo que devuelve el `MAX` sin filas."""

    def query(self, *args):
        return self

    def scalar(self):
        return None


# ── Estadísticas con filtros ─────────────────────────────────────────────────

@pytest.fixture(scope="module")
def dia(dia_chico):
    return {"fecha_inicio": dia_chico["fecha"], "fecha_fin": dia_chico["fecha"]}


@pytest.fixture(scope="module")
def redes(client):
    return [r["id_sm"] for r in client.get("/social-media").json()]


def _por(client, que, **params):
    respuesta = client.get(f"/mensajes/estadisticas/{que}", params=params)
    assert respuesta.status_code == 200, respuesta.text
    return respuesta.json()


def _conteo(client, **params):
    return client.get("/mensajes/conteo", params=params).json()["cantidad"]


def test_por_anio_con_fechas_cuenta_solo_ese_dia(client, dia, dia_chico):
    assert _por(client, "por-anio", **dia) == [{"anio": 2019, "cantidad": dia_chico["cantidad_dia"]}]


def test_por_anio_de_cada_red_suma_el_dia(client, dia, dia_chico, redes):
    total = sum(f["cantidad"] for r in redes for f in _por(client, "por-anio", id_sm=r, **dia))
    assert total == dia_chico["cantidad_dia"]


def test_por_red_y_por_foro_con_fechas_suman_el_dia(client, dia, dia_chico, redes):
    assert sum(f["cantidad"] for f in _por(client, "por-red-social", **dia)) == dia_chico["cantidad_dia"]
    por_foro = sum(f["cantidad"] for r in redes for f in _por(client, "por-foro", id_sm=r, **dia))
    assert por_foro == dia_chico["cantidad_dia"]


def _por_idioma(filas):
    return {f["idioma"]: f["cantidad"] for f in filas}


def test_por_idioma_con_fechas_coincide_con_el_conteo(client, dia):
    for idioma, cantidad in _por_idioma(_por(client, "por-idioma", **dia)).items():
        assert cantidad == _conteo(client, idiomas=[idioma], **dia), idioma


def test_por_idioma_filtra_y_cada_red_suma_lo_mismo(client, dia, redes):
    # Dos caminos distintos: sin red agrupa `messages` directo, con red pre-agrega por hilo.
    total = _por_idioma(_por(client, "por-idioma", prob_min=0.5, prob_max=0.95, **dia))
    assert total
    idioma = max(total, key=total.get)
    solo = _por(client, "por-idioma", idiomas=[idioma], prob_min=0.5, prob_max=0.95, **dia)
    assert _por_idioma(solo) == {idioma: total[idioma]}
    por_red = sum(_por_idioma(_por(client, "por-idioma", id_sm=r, idiomas=[idioma], prob_min=0.5, prob_max=0.95, **dia)).get(idioma, 0)
                  for r in redes)
    assert por_red == total[idioma]
    assert 0.5 <= solo[0]["probabilidad_promedio"] <= 0.95


def test_la_distribucion_con_filtros_coincide_por_los_dos_caminos(client, dia, redes):
    idioma = max(_por_idioma(_por(client, "por-idioma", **dia)).items(), key=lambda kv: kv[1])[0]
    filtros = dict(idiomas=[idioma], prob_min=0.2, prob_max=0.99, **dia)
    total = _por(client, "distribucion-probabilidad", **filtros)["total"]
    assert total == _conteo(client, **filtros)
    por_red = sum(_por(client, "distribucion-probabilidad", id_sm=r, **filtros)["total"] for r in redes)
    assert por_red == total


def test_pedir_solo_sin_detectar_no_devuelve_nada_en_las_estadisticas(client):
    # "Sin detectar" no es un idioma: mostrar todo sería lo contrario de lo pedido.
    sin_detectar = client.get("/mensajes/idiomas").json()["sin_detectar"]
    assert _por(client, "por-idioma", idiomas=[sin_detectar]) == []
    assert _por(client, "distribucion-probabilidad", idiomas=[sin_detectar])["total"] == 0


def test_el_conteo_suma_un_idioma_y_los_sin_detectar(client, dia):
    datos = client.get("/mensajes/idiomas").json()
    sin_detectar, idioma = datos["sin_detectar"], datos["idiomas"][0]
    juntos = _conteo(client, idiomas=[idioma, sin_detectar], **dia)
    assert juntos == _conteo(client, idiomas=[idioma], **dia) + _conteo(client, idiomas=[sin_detectar], **dia)


def test_la_cobertura_de_una_red(session, redes):
    total = crud.cobertura_de_la_ventana(session)["total"]
    assert crud.cobertura_de_la_ventana(session, id_sm=redes[0])["total"] <= total


# ── La ventana del corpus ────────────────────────────────────────────────────

def _config(session, clave):
    return session.query(Config.value_cfg).filter(Config.key_cfg == clave).scalar()


@pytest.mark.parametrize("salto, texto", [
    (0, "lo que se rehace es la recorrida"),
    (1, "Ventana movida de"),
    (2, "queda sin recolectar"),
    (3, "quedan sin recolectar"),
    (-1, "Ventana vuelta de"),
])
def test_mover_la_ventana_explica_lo_que_implica(session, salto, texto):
    actual = int(_config(session, "anio_en_curso"))
    marca = _config(session, "ventana_cambiada_en")
    r = crud.avanzar_ventana(session, actual + salto, forzar=True)
    session.expire_all()
    assert r["cambio"] is True and r["desde"] == actual and r["forzado"] is True
    assert texto in r["mensaje"] and "marcas de completitud" in r["mensaje"]
    assert int(_config(session, "anio_en_curso")) == actual + salto
    # Es lo que hace que el año nuevo se recolecte de verdad.
    assert _config(session, "ventana_cambiada_en") != marca


def test_avanzar_un_anio_no_necesita_forzar(session):
    actual = int(_config(session, "anio_en_curso"))
    assert crud.avanzar_ventana(session, actual + 1)["forzado"] is False


def test_volver_antes_del_piso_lo_baja_en_la_misma_transaccion(session):
    piso = int(_config(session, "anio_inicio_corpus"))
    r = crud.avanzar_ventana(session, piso - 1, forzar=True)
    session.expire_all()
    assert r["piso_nuevo"] == piso - 1 and f"piso del corpus bajó a {piso - 1}" in r["mensaje"]
    assert int(_config(session, "anio_inicio_corpus")) == piso - 1


def test_una_clave_que_falta_en_config_se_dice_con_su_nombre(session):
    with pytest.raises(LookupError, match="no_existe"):
        crud._valor_config(session, "no_existe")


# ── Fichas ───────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("ficha, motivo", [
    ([], "no es un objeto"),
    ({"version": 999}, "no soportada"),
    ({"version": crud.FICHA_VERSION}, "autor"),
    ({"version": crud.FICHA_VERSION, "author": "   "}, "autor"),
    ({"version": crud.FICHA_VERSION, "author": "Ana"}, "run de origen"),
    ({"version": crud.FICHA_VERSION, "author": "Ana", "run": {"id_r": True}}, "run de origen"),
    ({"version": crud.FICHA_VERSION, "author": "Ana", "run": {"id_r": 1, "date_r": "ayer"}}, "fecha"),
    ({"version": crud.FICHA_VERSION, "author": "Ana", "run": {"id_r": 1}}, "fecha"),
    ({"version": crud.FICHA_VERSION, "author": "Ana", "run": {"id_r": 1, "date_r": "2026-01-01T10:00:00"}}, "evaluaciones"),
    ({"version": crud.FICHA_VERSION, "author": "Ana", "run": {"id_r": 1, "date_r": "2026-01-01T10:00:00"},
      "evaluations": [{"name_em": "x"}]}, "name_em"),
])
def test_una_ficha_invalida_se_rechaza_con_su_motivo(ficha, motivo):
    with pytest.raises(ValueError, match=motivo):
        crud._validate_ficha(ficha)


def test_la_fecha_de_una_ficha_se_guarda_en_hora_local():
    fecha = crud._validate_ficha({"version": crud.FICHA_VERSION, "author": "Ana",
                                  "run": {"id_r": 1, "date_r": "2026-01-01T10:00:00+00:00"},
                                  "evaluations": [{"name_em": "x", "results_ev": {}}]})
    assert fecha.tzinfo is None
    assert fecha == datetime(2026, 1, 1, 7)         # los contenedores están en -03:00


def test_los_avisos_dicen_si_el_corpus_es_comparable(session, snapshot_2019):
    assert "sin snapshot" in crud._snapshot_warnings(session, None)[0]
    assert "No tenés un snapshot" in crud._snapshot_warnings(session, {"name_ss": nombre_unico("otro")})[0]
    distinto = crud._snapshot_warnings(session, {"name_ss": snapshot_2019.name_ss, "msg_qtty_ss": 1})
    assert "no es el mismo corpus" in distinto[0]
    igual = crud._snapshot_warnings(session, {"name_ss": snapshot_2019.name_ss, "msg_qtty_ss": snapshot_2019.msg_qtty_ss})
    assert igual == []


def test_borrar_un_run_importado_inexistente(session):
    with pytest.raises(LookupError):
        crud.delete_imported_run(session, 999999)


@pytest.fixture
def run_en_finished(run_terminado, session):
    """`run_terminado`, para romperle algo. Sin commit: se descarta al terminar."""
    run = session.get(Run, run_terminado["id_r"])
    return run


def test_la_ficha_de_un_run_sin_fecha_no_se_exporta(session, run_en_finished):
    run_en_finished.date_r = None
    session.flush()
    with pytest.raises(ValueError, match="no tiene fecha"):
        crud.run_ficha(session, run_en_finished.id_r)


def test_la_ficha_de_un_run_sin_autor_necesita_el_usuario_del_env(session, run_en_finished, monkeypatch):
    run_en_finished.user_1 = None
    session.flush()
    parchear_dentro_de_crud(monkeypatch, "local_user_name", lambda: None)
    with pytest.raises(ValueError, match="no tiene autor"):
        crud.run_ficha(session, run_en_finished.id_r)


def test_la_ficha_saltea_las_evaluaciones_sin_terminar(session, run_en_finished):
    evaluaciones = session.query(Evaluation).filter(Evaluation.id_r == run_en_finished.id_r).all()
    evaluaciones[0].status_ev = "ERROR"
    session.flush()
    ficha = crud.run_ficha(session, run_en_finished.id_r)
    assert {e["name_em"] for e in ficha["evaluations"]} == {
        e.evaluation_method_1.name_em for e in evaluaciones[1:]}


def test_la_ficha_sin_ninguna_evaluacion_terminada_no_se_exporta(session, run_en_finished):
    for ev in session.query(Evaluation).filter(Evaluation.id_r == run_en_finished.id_r):
        ev.status_ev = "ERROR"
    session.flush()
    with pytest.raises(ValueError, match="ninguna evaluación"):
        crud.run_ficha(session, run_en_finished.id_r)


def test_las_fuentes_de_un_run_sin_filtro_de_foros(session, run_en_finished):
    run_en_finished.params_r = {}
    assert crud.run_sources(session, run_en_finished) is None


# ── Runs ─────────────────────────────────────────────────────────────────────

def test_un_run_con_topicos_no_se_borra(session, run_en_finished):
    run_en_finished.status_r = "INTERRUPTED"
    session.flush()
    with pytest.raises(ValueError, match="tópicos o evaluaciones"):
        crud.delete_run(session, run_en_finished.id_r)


def test_el_proximo_run_es_el_primero_en_ready(session):
    proximo = crud.proximo_run(session)
    primero = session.query(Run.id_r).filter(Run.status_r == "READY").order_by(Run.id_r).first()
    assert (proximo.id_r if proximo else None) == (primero[0] if primero else None)


def test_recuperar_lo_colgado_pasa_a_interrumpido(session, run_en_finished):
    run_en_finished.status_r = "RUNNING"
    session.flush()
    assert crud.recuperar_runs_colgados(session) >= 1
    session.expire_all()
    assert session.get(Run, run_en_finished.id_r).status_r == "INTERRUPTED"


def test_recuperar_evaluaciones_colgadas(session, run_en_finished):
    ev = session.query(Evaluation).filter(Evaluation.id_r == run_en_finished.id_r).first()
    ev.status_ev = "RUNNING"
    session.flush()
    assert crud.recover_hung_evaluations(session) >= 1
    session.expire_all()
    assert session.query(Evaluation).filter_by(id_r=ev.id_r, id_em=ev.id_em).one().status_ev == "INTERRUPTED"


def test_sin_topicos_no_se_encola_ninguna_evaluacion(session, pipeline_limpieza):
    run = crud.crear_run(session, id_pp=pipeline_limpieza, desc_r="Sin tópicos")
    assert crud.enqueue_run_evaluations(session, run.id_r) == 0


# ── Guardar resultados ───────────────────────────────────────────────────────

def _topico(idx=0, **extra):
    return {"topic_id": idx, "words": [("hola", 0.5)], **extra}


def test_sin_nada_para_guardar_no_se_toca_la_base(session):
    # Una sesión que explotaría si alguien la usara.
    assert crud.guardar_versiones_mensajes(None, 1, []) is None
    assert crud.guardar_topicos(None, 1, []) == {}
    assert crud.hilos_de_mensajes(None, []) == {}
    assert crud.guardar_asignaciones_mensajes(None, []) is None
    assert crud.guardar_asignaciones_hilos(None, []) is None
    assert crud.foros_inexistentes(None, []) == []


def test_un_topico_repetido_se_rechaza(session):
    with pytest.raises(ValueError, match="repetido"):
        crud.guardar_topicos(session, 1, [_topico(1), _topico(1)])


def test_un_nombre_de_topico_largo_se_recorta(session, run_en_finished):
    # Con un índice que el run no usa: el nombre tiene un tope de 100.
    mapa = crud.guardar_topicos(session, run_en_finished.id_r, [_topico(9999, name="x" * 150)])
    assert len(mapa) == 1
    nombre = session.query(DynamicTopic.name_dt).filter(DynamicTopic.id_r == run_en_finished.id_r,
                                                        DynamicTopic.topic_idx_dt == 9999).scalar()
    assert nombre == "x" * 97 + "..."


@pytest.mark.parametrize("asignaciones, topicos, motivo", [
    ([(1, 0, 0.5), (1, 0, 0.5)], [_topico()], "duplicados"),
    ([(1, 5, 0.5)], [_topico()], "no figuran entre"),
])
def test_un_resultado_inconsistente_no_se_guarda(session, asignaciones, topicos, motivo):
    with pytest.raises(ValueError, match=motivo):
        crud.guardar_resultado_modelo(session, 1, topicos, asignaciones)


# ── Muestreos con poco ───────────────────────────────────────────────────────

def test_el_muestreo_de_un_snapshot_inexistente_no_devuelve_el_corpus(client):
    # Una muestra vacía es la lectura honesta de "ese corte no existe".
    assert client.get("/mensajes/muestreo", params={"id_ss": 999999, "cantidad": 5}).json() == []


def test_sin_mensajes_no_hay_techo_ni_muestra():
    assert crud._techo_de_ids(SinFilas(), None) is None
    assert crud._elegir_ids_procesados_al_azar(SinFilas(), 1, cantidad=5) == []


def test_un_snapshot_sobre_un_corpus_vacio_se_rechaza():
    with pytest.raises(ValueError, match="corpus vacío"):
        crud.crear_snapshot(SinFilas(), "x")


def test_el_sandbox_de_un_pipeline_sin_procesar_no_devuelve_nada(session):
    assert crud.muestrear_comparacion_mensajes(session, 999999, cantidad=5) == []


def test_el_sandbox_se_queda_con_el_primer_sorteo_si_alcanza(session, run_terminado, monkeypatch):
    """El camino rápido: si los candidatos al azar alcanzan, no cae al ORDER BY RAND()."""
    from lib.db_manager.models import MessageVersion

    ids = [f[0] for f in session.query(MessageVersion.id_m).filter(MessageVersion.id_pp == run_terminado["id_pp"]).limit(5)]
    monkeypatch.setattr(crud.random, "sample", lambda poblacion, cuantos: ids)
    elegidos = crud._elegir_ids_procesados_al_azar(session, run_terminado["id_pp"], cantidad=3)
    assert len(elegidos) == 3 and set(elegidos) <= set(ids)


def test_el_sandbox_filtra_por_red(client, run_terminado, session):
    from lib.db_manager.models import Forum

    id_sm = session.query(Forum.id_sm).filter(Forum.id_f == run_terminado["foros"][0]).scalar()
    respuesta = client.get("/preprocessing/sandbox/muestreo", params={"id_pp": run_terminado["id_pp"], "id_sm": id_sm,
                                                                      "cantidad": 3})
    assert respuesta.status_code == 200 and len(respuesta.json()) == 3


# ── Validaciones sueltas ─────────────────────────────────────────────────────

def test_una_ventana_sin_hora_es_valida():
    assert crud.validar_ventana(None) is None


def test_una_ventana_que_vence_antes_del_reset_no_arranca_nunca():
    motivo = crud.validar_ventana(time(1, 0), max_execution=timedelta(hours=1), hora_reset=time(3, 0))
    assert "vence antes del reset" in motivo


@pytest.mark.parametrize("nombre", ["   ", "x" * 500])
def test_un_nombre_de_usuario_invalido_se_rechaza(session, nombre):
    with pytest.raises(ValueError, match="Nombre de usuario inválido"):
        crud.get_or_create_user(session, nombre)
