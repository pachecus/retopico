"""El recorrido entero sobre mensajes reales del 2019: preprocesamiento, modelo y
evaluación, con el orquestador de procesamiento de verdad (ver `run_terminado`
en conftest.py). Lo de acá revisa lo que dejó en la base, leído por la API.
"""

import pytest

pytestmark = [pytest.mark.db, pytest.mark.lento]


def test_el_run_termina_bien(client, run_terminado):
    run = client.get(f"/runs/{run_terminado['id_r']}").json()
    assert run["status_r"] == "FINISHED"
    assert run["tipo"] == "modelo" and run["modelo"] == "LDA"
    assert run["snapshot"] == "2019"


def test_se_preprocesaron_todos_los_mensajes_del_dia(client, run_terminado):
    cobertura = client.get(f"/runs/{run_terminado['id_r']}/cobertura").json()
    assert cobertura["total"] == run_terminado["cantidad"]
    assert cobertura["completo"] is True and cobertura["faltan"] == 0


def test_el_texto_limpio_sale_en_minusculas_y_sin_urls(client, run_terminado):
    # El pipeline es del run, así que todo lo que procesó es de ese día y foro.
    muestra = client.get("/preprocessing/sandbox/muestreo", params={
        "id_pp": run_terminado["id_pp"], "cantidad": 50})
    assert muestra.status_code == 200, muestra.text
    filas = muestra.json()
    assert filas
    for fila in filas:
        limpio = fila["mensaje_limpio"] or ""
        assert limpio == limpio.lower()
        assert "http" not in limpio and "@" not in limpio


def test_el_modelo_guardo_sus_topicos(client, run_terminado, engine):
    from lib.db_manager import crud
    from lib.db_manager.database import SessionLocal

    with SessionLocal() as sesion:
        topicos = crud.topics_of_run(sesion, run_terminado["id_r"])
        asignaciones = crud.topic_assignments(sesion, run_terminado["id_r"])

    reales = [t for t in topicos if not t.is_outlier_dt]
    assert len(reales) == 3
    assert all(t.keywords_dt for t in reales)
    assert asignaciones
    assert set(asignaciones.values()) <= {t.id_dt for t in topicos}


def test_terminar_el_run_encola_y_corre_todos_los_metodos(client, run_terminado):
    evaluaciones = {e["name_em"]: e for e in
                    client.get(f"/runs/{run_terminado['id_r']}/evaluations").json()}
    assert set(evaluaciones) == set(run_terminado["metodos"])
    for nombre, ev in evaluaciones.items():
        assert ev["status_ev"] == "FINISHED", (nombre, ev["results_ev"])
        assert "global" in ev["results_ev"]
    assert 0 < evaluaciones["topic_diversity"]["results_ev"]["global"]["value"] <= 1
    assert evaluaciones["source_flow"]["results_ev"]["global"]["messages"] > 0


def test_el_log_y_el_progreso_del_run_se_leen_por_la_api(client, run_terminado):
    log = client.get(f"/runs/{run_terminado['id_r']}/log")
    assert log.status_code == 200, log.text
    progreso = client.get(f"/runs/{run_terminado['id_r']}/progress")
    assert progreso.status_code == 200, progreso.text


def test_inferencia_con_la_instancia_ya_entrenada(client, run_terminado, snapshot_2019):
    """Una segunda corrida de la misma instancia no puede ser de entrenamiento."""
    respuesta = client.post("/runs", json={
        "id_pp": run_terminado["id_pp"], "id_mi": run_terminado["id_mi"],
        "id_ss": snapshot_2019.id_ss, "is_training_r": True,
    })
    assert respuesta.status_code == 400
    assert "entrenamiento previo" in respuesta.json()["detail"]
