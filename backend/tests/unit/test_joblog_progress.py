"""El progreso de un run leído de su log (`lib/joblog/progress.py`) y la lectura
de los logs (`lib/joblog/jsonl.py`).

`summarize_progress` es una función pura: se prueba con logs armados a mano,
con las fechas fijas y el `now` pasado, para que el restante se pueda calcular.
"""

from datetime import datetime, timedelta

import pytest

from lib.joblog import jsonl
from lib.joblog.progress import summarize_progress

T0 = datetime(2026, 1, 1, 10, 0, 0)


def _linea(segundos, evento, **campos):
    return {"ts": (T0 + timedelta(seconds=segundos)).isoformat(), "event": evento, **campos}


def _ahora(segundos):
    return T0 + timedelta(seconds=segundos)


# ── Sin nada que medir ───────────────────────────────────────────────────────

@pytest.mark.parametrize("lineas", [
    [],
    [{"event": "start"}],                               # sin fecha
    [{"ts": "ayer", "event": "start"}, {"ts": None}],   # fechas que no se leen
])
def test_un_log_vacio_o_sin_fechas_no_tiene_fase(lineas):
    resumen = summarize_progress(lineas, now=_ahora(10))
    assert resumen["phase"] is None and resumen["elapsed_secs"] is None


def test_un_run_terminado_dice_su_estado_y_cuanto_duro():
    resumen = summarize_progress([_linea(0, "start"), _linea(90, "end", status="ERROR")], now=_ahora(500))
    assert (resumen["phase"], resumen["finished"], resumen["status"]) == ("Terminado", True, "ERROR")
    assert resumen["elapsed_secs"] == 90                # hasta el `end`, no hasta ahora


def test_las_lineas_sin_fecha_se_saltean():
    lineas = [_linea(0, "start"), {"event": "end", "status": "FINISHED"}, _linea(5, "corpus_cargado")]
    resumen = summarize_progress(lineas, now=_ahora(20))
    assert resumen["phase"] == "Preparando el modelo" and not resumen["finished"]


# ── Las fases ────────────────────────────────────────────────────────────────

def test_una_fase_sin_avance_medible_dice_cuanto_lleva_sin_inventar_un_restante():
    lineas = [_linea(0, "start"), _linea(10, "corpus_cargado"), _linea(30, "btm_gibbs_start")]
    resumen = summarize_progress(lineas, now=_ahora(100))
    assert resumen["phase"] == "BTM: muestreo de Gibbs"
    # `btm_gibbs_start` se loguea al arrancar el muestreo: la fase cuenta desde ahí, y
    # no desde `corpus_cargado`, que es el fin de la anterior.
    assert resumen["phase_elapsed_secs"] == 70
    assert resumen["elapsed_secs"] == 100
    assert (resumen["done"], resumen["fraction"], resumen["eta_secs"]) == (None, None, None)


def test_un_evento_desconocido_no_cambia_la_fase():
    lineas = [_linea(0, "start"), _linea(10, "lda_fit_start"), _linea(50, "un_warning_cualquiera")]
    resumen = summarize_progress(lineas, now=_ahora(60))
    assert resumen["phase"] == "LDA: entrenamiento" and resumen["phase_elapsed_secs"] == 50


def test_los_avances_de_una_fase_anterior_no_cuentan():
    lineas = [_linea(0, "etm_entrenamiento_inicio"), _linea(10, "etm_epoca", epoca=5, epocas=5),
              _linea(20, "etm_fit_completo")]
    resumen = summarize_progress(lineas, now=_ahora(30))
    assert resumen["phase"] == "Inferencia" and resumen["done"] is None


# ── El avance y el restante ──────────────────────────────────────────────────

def test_el_preprocesamiento_toma_el_total_de_preprocessing_start():
    lineas = [_linea(0, "start"), _linea(10, "preprocessing_start", pending=1000),
              _linea(30, "progreso", procesados=200), _linea(50, "progreso", procesados=400)]
    resumen = summarize_progress(lineas, now=_ahora(60))
    assert (resumen["phase"], resumen["done"], resumen["total"], resumen["unit"]) == (
        "Preprocesamiento", 400, 1000, "mensajes")
    assert resumen["fraction"] == pytest.approx(0.4)
    # 200 mensajes en 20 s: faltan 600, 60 s, menos los 10 que pasaron desde la última línea.
    assert resumen["eta_secs"] == pytest.approx(50)


def test_un_log_viejo_sin_total_muestra_cuantos_van():
    lineas = [_linea(0, "start"), _linea(30, "progreso", procesados=200)]
    resumen = summarize_progress(lineas, now=_ahora(40))
    assert (resumen["done"], resumen["total"], resumen["fraction"], resumen["eta_secs"]) == (200, None, None, None)


def test_con_un_solo_avance_el_ritmo_se_mide_desde_el_inicio_de_la_fase():
    lineas = [_linea(0, "gsdmm_init"), _linea(10, "gsdmm_vocabulario_listo"),
              _linea(40, "gsdmm_iteracion", iteracion=3, iteraciones=10)]
    resumen = summarize_progress(lineas, now=_ahora(40))
    assert resumen["unit"] == "iteraciones" and resumen["fraction"] == pytest.approx(0.3)
    # El muestreo arrancó con `gsdmm_vocabulario_listo`, a los 10 s, y no con
    # `gsdmm_init`: el vocabulario no cuenta. 3 iteraciones en 30 s, faltan 7.
    assert resumen["eta_secs"] == pytest.approx(70)


def test_una_fase_que_abre_un_avance_cuenta_desde_la_linea_anterior():
    """Un avance se loguea con el trabajo ya hecho: el primer lote empezó antes."""
    lineas = [_linea(0, "llm_fit_done"), _linea(30, "llm_assign_progress", batch=1, total_batches=4)]
    resumen = summarize_progress(lineas, now=_ahora(30))
    assert resumen["phase"] == "LLM: asignación de mensajes"
    assert resumen["phase_elapsed_secs"] == 30
    assert resumen["eta_secs"] == pytest.approx(90)      # 1 lote en 30 s, faltan 3


def test_el_ritmo_es_el_de_los_ultimos_avances():
    """El primer lote arrastra el arranque: si contara, el restante saldría de más."""
    lineas = [_linea(0, "llm_discovery_start"), _linea(600, "llm_discovery_progress", batch=1, total_batches=100)]
    lineas += [_linea(600 + 10 * i, "llm_discovery_progress", batch=1 + i, total_batches=100) for i in range(1, 30)]
    ultima = 600 + 10 * 29
    resumen = summarize_progress(lineas, now=_ahora(ultima))
    assert resumen["done"] == 30 and resumen["unit"] == "lotes"
    assert resumen["eta_secs"] == pytest.approx(70 * 10)   # 10 s por lote, no el promedio con los 600 iniciales


def test_el_restante_no_es_negativo_ni_el_avance_pasa_del_total():
    lineas = [_linea(0, "etm_entrenamiento_inicio"), _linea(10, "etm_epoca", epoca=1, epocas=4),
              _linea(20, "etm_epoca", epoca=6, epocas=4)]
    resumen = summarize_progress(lineas, now=_ahora(10_000))
    assert resumen["fraction"] == 1.0 and resumen["eta_secs"] == 0.0


def test_un_avance_sin_su_campo_no_cuenta():
    lineas = [_linea(0, "llm_assign_progress", total_batches=10), _linea(5, "llm_assign_progress", batch=None)]
    resumen = summarize_progress(lineas, now=_ahora(10))
    assert resumen["phase"] == "LLM: asignación de mensajes" and resumen["done"] is None


def test_sin_tiempo_transcurrido_no_hay_ritmo():
    lineas = [_linea(0, "etm_epoca", epoca=2, epocas=10)]
    resumen = summarize_progress(lineas, now=_ahora(0))
    assert resumen["fraction"] == pytest.approx(0.2) and resumen["eta_secs"] is None


# ── Leer los logs ────────────────────────────────────────────────────────────

@pytest.fixture
def logs(tmp_path, monkeypatch):
    monkeypatch.setattr(jsonl, "LOGS_DIR", tmp_path)
    return tmp_path


def test_una_linea_cortada_se_descarta_y_las_vacias_se_saltean(logs):
    (logs / "processing").mkdir()
    (logs / "processing" / "run_1.jsonl").write_text(
        '{"event": "start"}\n\n   \n{"event": "progreso", "procesados": 3}\n{"event": "fa', encoding="utf-8")
    assert jsonl.leer_log("processing", "run_1") == [{"event": "start"}, {"event": "progreso", "procesados": 3}]


@pytest.mark.parametrize("area, nombre", [("../etc", "passwd"), ("processing", "../../secreto")])
def test_un_nombre_de_log_con_rutas_se_rechaza(logs, area, nombre):
    with pytest.raises(ValueError, match="Nombre de log inválido"):
        jsonl.leer_log(area, nombre)


def test_escribir_un_log_con_rutas_en_el_nombre_se_rechaza(logs):
    with pytest.raises(ValueError, match="Nombre de log inválido"):
        jsonl.JobLog("processing", "run_1/../../afuera")


def test_el_ultimo_diagnostico_ilegible_o_inexistente_es_none(logs):
    assert jsonl.ultimo_diagnostico() is None                    # sin carpeta
    carpeta = logs / jsonl._AREA_SALUD
    carpeta.mkdir()
    assert jsonl.ultimo_diagnostico() is None                    # carpeta vacía
    (carpeta / "parada.json").write_text("{cortado", encoding="utf-8")
    assert jsonl.ultimo_diagnostico() is None                    # no se puede leer: no rompe la página


def test_listar_rechaza_un_area_o_prefijo_con_rutas_y_sin_carpeta_da_vacio(logs):
    with pytest.raises(ValueError, match="Área inválida"):
        jsonl.listar_logs("../etc")
    with pytest.raises(ValueError, match="Prefijo inválido"):
        jsonl.listar_logs("processing", "../x")
    assert jsonl.listar_logs("processing") == []
