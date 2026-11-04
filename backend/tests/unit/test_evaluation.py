"""Métodos de evaluación y el gestor que los corre.

Librería pura: los datos de un run se arman a mano con `EvaluationInput`.
"""

import json

import pytest

from lib.evaluation import manager
from lib.evaluation.input import EvaluationInput, Topic, build_topic, parse_topic_name, tokenize
from lib.evaluation.methods import available, get

# Dos temas que no se pisan (fútbol y lluvia) y el grupo sin tópico.
FUTBOL = ["gol", "partido", "cuadro", "hinchada", "clásico"]
LLUVIA = ["lluvia", "frío", "invierno", "paraguas", "temporal"]

TEXTOS = {
    1: "gol partido cuadro clásico",
    2: "hinchada gol clásico partido",
    3: "cuadro hinchada gol",
    4: "lluvia frío invierno",
    5: "paraguas lluvia temporal frío",
    6: "invierno temporal lluvia",
    7: "nada que ver con nada",
}


def _topico(palabras, outlier=False):
    pesos = [round(1 / (i + 1), 3) for i in range(len(palabras))]
    return build_topic(", ".join(palabras), [[p, w] for p, w in zip(palabras, pesos)], outlier)


@pytest.fixture
def datos():
    return EvaluationInput(
        id_r=1,
        topics={10: _topico(FUTBOL), 20: _topico(LLUVIA), -1: build_topic("Sin tópico", None, True)},
        assignments={1: 10, 2: 10, 3: 10, 4: 20, 5: 20, 6: 20, 7: -1},
        texts=TEXTOS,
        source_counts=[
            {"id_sm": 1, "source": "Reddit", "id_f": 5, "forum": "r/uruguay", "id_dt": 10, "messages": 3},
            {"id_sm": 2, "source": "YouTube", "id_f": 8, "forum": "canal", "id_dt": 20, "messages": 2},
            {"id_sm": 1, "source": "Reddit", "id_f": 5, "forum": "r/uruguay", "id_dt": 20, "messages": 1},
        ],
    )


# ── Entrada ──────────────────────────────────────────────────────────────────

def test_tokenize_pasa_a_minusculas_y_tolera_none():
    assert tokenize("Uruguay  GANÓ") == ["uruguay", "ganó"]
    assert tokenize(None) == []


def test_parse_topic_name_descarta_la_palabra_cortada():
    assert parse_topic_name("gol, partido, cuad...") == ["gol", "partido"]
    assert parse_topic_name(None) == []


def test_build_topic_sin_keywords_saca_las_palabras_del_nombre_y_queda_sin_pesos():
    topico = build_topic("gol, partido", None)
    assert topico.words == ["gol", "partido"] and topico.weights == []


def test_build_topic_con_un_peso_invalido_queda_sin_pesos():
    topico = build_topic("x", [["gol", 0.5], ["partido", "mucho"]])
    assert topico.words == ["gol", "partido"] and topico.weights == []


def test_top_words_en_minusculas_y_sin_repetir():
    topico = Topic(words=["Uruguay", "uruguay", "gol"], weights=[0.5, 0.4, 0.1])
    assert topico.top_words(10) == ["uruguay", "gol"]
    assert topico.top_weights(10) == {"uruguay": 0.5, "gol": 0.1}


# ── Gestor ───────────────────────────────────────────────────────────────────

def test_cada_metodo_documentado_esta_registrado():
    assert set(available()) >= {
        "source_flow", "topic_diversity", "coherence_npmi", "coherence_cv",
        "assignment_coverage", "topic_similarity", "coherence_npmi_weighted",
    }


def test_metodo_inexistente_da_error():
    with pytest.raises(Exception, match="no_existe"):
        get("no_existe")


@pytest.mark.parametrize("clave", sorted(available()))
def test_cada_metodo_respeta_el_contrato_de_results_ev(clave, datos):
    resultado = manager.evaluate(clave, datos)

    assert resultado["version"] == manager.RESULTS_VERSION
    assert resultado["method"] == clave
    assert isinstance(resultado["global"], dict)
    assert all(isinstance(k, str) for k in resultado["per_topic"])
    # Tiene que poder guardarse tal cual en `results_ev`.
    json.dumps(resultado, allow_nan=False)


@pytest.mark.parametrize("clave", sorted(available()))
def test_cada_metodo_pide_solo_campos_que_existen(clave):
    from lib.evaluation.input import INPUT_FIELDS

    assert manager.requirements(clave) <= INPUT_FIELDS


def test_resultado_fuera_de_contrato_se_rechaza():
    with pytest.raises(manager.InvalidResult):
        manager._validate("x", {"per_topic": {}})
    with pytest.raises(manager.InvalidResult):
        manager._validate("x", {"global": {}, "detail": []})


def test_error_result_no_lleva_global():
    resultado = manager.error_result("topic_diversity", "sin tópicos")
    assert resultado["error"] == "sin tópicos" and "global" not in resultado


# ── Métodos ──────────────────────────────────────────────────────────────────

def test_diversidad_de_temas_que_no_se_pisan_es_uno(datos):
    resultado = manager.evaluate("topic_diversity", datos)["global"]
    assert resultado["value"] == 1.0
    # El grupo sin tópico no cuenta en el global.
    assert resultado["topics"] == 2


def test_diversidad_baja_si_los_temas_repiten_palabras():
    datos = EvaluationInput(id_r=1, topics={1: _topico(FUTBOL), 2: _topico(FUTBOL)})
    assert manager.evaluate("topic_diversity", datos)["global"]["value"] == 0.5


def test_diversidad_sin_palabras_falla():
    with pytest.raises(ValueError):
        manager.evaluate("topic_diversity", EvaluationInput(id_r=1, topics={1: Topic()}))


def test_similaridad_de_temas_disjuntos_es_cero(datos):
    resultado = manager.evaluate("topic_similarity", datos)
    assert resultado["global"]["value"] == 0
    assert resultado["detail"]["skipped"]["outliers"] == [-1]


def test_coherencia_de_temas_bien_armados_es_positiva(datos):
    assert manager.evaluate("coherence_npmi", datos)["global"]["value"] > 0


def test_cobertura_supera_al_azar(datos):
    assert manager.evaluate("assignment_coverage", datos)["global"]["value"] > 1


def test_source_flow_cuenta_mensajes_por_red(datos):
    resultado = manager.evaluate("source_flow", datos)
    assert resultado["global"]["messages"] == 6
    assert resultado["global"]["per_source"] == {"1": 4, "2": 2}
    # Un tópico con mensajes de una sola red tiene entropía 0.
    assert resultado["per_topic"]["10"]["source_entropy"] == 0
