"""Modelos de tópicos, a través de `ejecutar_modelo` como los usa el orquestador.

Sólo los que no necesitan embeddings ni bajar nada: LDA, BTM, GSDMM y BDP.
BERTopic, el ETM y el LLM quedan afuera (piden modelos de HuggingFace o vectores
pre-entrenados).
"""

import numpy as np
import pytest

from lib.nlp_processor.ejecucion import ConfigEjecucion, ejecutar_modelo, ruta_artefacto, separar_config
from lib.nlp_processor.models.registro import MODELOS, ModeloNoRegistrado, obtener_clase
from lib.nlp_processor.resultado import Asignaciones, normalizar_asignaciones

FUTBOL = "gol partido cuadro hinchada clásico estadio jugador técnico"
LLUVIA = "lluvia frío invierno paraguas temporal viento nube pronóstico"


def _corpus(n=30):
    """Mensajes cortos de dos temas que no comparten palabras."""
    rng = np.random.default_rng(0)
    textos = []
    for i in range(n):
        tema = (FUTBOL if i % 2 == 0 else LLUVIA).split()
        textos.append(" ".join(rng.choice(tema, size=5, replace=False)))
    return textos


# Hiperparámetros chicos para que cada modelo entrene en segundos.
MODELOS_LIVIANOS = {
    "LDA": {"num_topics": 2, "max_iter": 10, "min_df": 1},
    "BTM": {"num_topics": 2, "iterations": 50},
    "GSDMM": {"num_topics": 4, "iterations": 10},
    "BDP": {"iterations": 50, "max_topics": 5, "min_biterms": 1},
}


def test_registro_cubre_los_ocho_modelos():
    assert set(MODELOS) == {"btm", "bdp", "llm", "llm_dos_modelos", "bertopic", "lda", "gsdmm", "etm"}


def test_obtener_clase_ignora_mayusculas_y_espacios():
    assert obtener_clase(" LDA ") is MODELOS["lda"]
    with pytest.raises(ModeloNoRegistrado, match="registrados|Registrados"):
        obtener_clase("word2vec")


@pytest.mark.lento
@pytest.mark.parametrize("nombre", sorted(MODELOS_LIVIANOS))
def test_modelo_entrena_guarda_y_vuelve_a_cargar(nombre, tmp_path):
    clase = obtener_clase(nombre)
    textos = _corpus()
    ids = list(range(100, 100 + len(textos)))
    ruta = ruta_artefacto(tmp_path, 1, clase)

    entrenado = ejecutar_modelo(clase, MODELOS_LIVIANOS[nombre], textos, ids,
                                entrenar=True, ruta_artefacto=ruta)

    asig = entrenado.asignaciones
    assert list(asig.ids) == ids
    ids_topicos = {t["topic_id"] for t in entrenado.topicos}
    assert set(asig.topic_idx) <= ids_topicos
    for topico in entrenado.topicos:
        if not topico.get("is_outlier"):
            assert topico["words"], f"{nombre}: tópico {topico['topic_id']} sin palabras"
    assert ruta.exists()

    # Inferencia: carga el artefacto en vez de entrenar, y asigna lo mismo.
    cargado = ejecutar_modelo(clase, {}, textos, ids, entrenar=False, ruta_artefacto=ruta)
    assert list(cargado.asignaciones.topic_idx) == list(asig.topic_idx)


@pytest.mark.lento
def test_lda_separa_dos_temas_que_no_se_pisan(tmp_path):
    clase = obtener_clase("LDA")
    textos = _corpus()
    ids = list(range(len(textos)))
    resultado = ejecutar_modelo(clase, MODELOS_LIVIANOS["LDA"], textos, ids,
                                entrenar=True, ruta_artefacto=ruta_artefacto(tmp_path, 1, clase))

    topicos = resultado.asignaciones.topic_idx
    pares, impares = set(topicos[0::2]), set(topicos[1::2])
    assert len(pares) == 1 and len(impares) == 1 and pares != impares


def test_inferencia_sin_modelo_entrenado_da_error(tmp_path):
    clase = obtener_clase("LDA")
    with pytest.raises(FileNotFoundError):
        ejecutar_modelo(clase, {}, ["a b"], [1], entrenar=False,
                        ruta_artefacto=tmp_path / "no_existe.pkl")


def test_unidad_hilo_sin_ids_de_hilo_da_error(tmp_path):
    _, config = separar_config({"unidad": "hilo"})
    with pytest.raises(ValueError, match="ids_hilo"):
        ejecutar_modelo(obtener_clase("LDA"), {}, ["a b"], [1], entrenar=True,
                        ruta_artefacto=tmp_path / "m.pkl", config=config)


@pytest.mark.lento
def test_unidad_hilo_le_da_a_cada_mensaje_el_topico_de_su_hilo(tmp_path):
    textos = _corpus(20)
    ids = list(range(len(textos)))
    # Dos mensajes por hilo, del mismo tema.
    ids_hilo = [i - i % 2 for i in ids]
    textos = [textos[i - i % 2] for i in ids]
    hiper, config = separar_config({**MODELOS_LIVIANOS["LDA"], "unidad": "hilo"})

    resultado = ejecutar_modelo(obtener_clase("LDA"), hiper, textos, ids, ids_hilo=ids_hilo,
                                entrenar=True, ruta_artefacto=tmp_path / "m.pkl", config=config)

    assert list(resultado.asignaciones.ids) == ids
    topicos = resultado.asignaciones.topic_idx
    assert all(topicos[i] == topicos[i + 1] for i in range(0, len(ids), 2))


def test_separar_config_no_pasa_claves_de_ejecucion_al_modelo():
    hiper, config = separar_config({"num_topics": 5, "unidad": "hilo", "derivar_hilos": False})
    assert hiper == {"num_topics": 5}
    assert isinstance(config, ConfigEjecucion) and config.unidad == "hilo"


def test_separar_config_rechaza_valores_invalidos():
    with pytest.raises(ValueError):
        separar_config({"unidad": "parrafo"})


# ── Asignaciones ─────────────────────────────────────────────────────────────

def test_normalizar_matriz_toma_el_topico_mas_probable():
    asig = normalizar_asignaciones([[0.1, 0.9], [0.7, 0.3]], [5, 6])
    assert list(asig.topic_idx) == [1, 0]
    assert list(asig.scores) == [0.9, 0.7]


def test_normalizar_rechaza_largos_distintos():
    with pytest.raises(ValueError):
        normalizar_asignaciones([[0.1, 0.9]], [5, 6])
    with pytest.raises(ValueError):
        Asignaciones(ids=[1, 2], topic_idx=[0], scores=[1.0])


def test_normalizar_rechaza_cualquier_otra_cosa():
    with pytest.raises(TypeError):
        normalizar_asignaciones("no es una matriz", [1])


@pytest.mark.parametrize("nombre", ["LDA", "BTM", "GSDMM", "BDP", "ETM"])
def test_sin_log_cada_modelo_usa_el_de_base(nombre):
    """Un modelo creado sin `JobLog` usa el log nulo de `models.base`, el mismo
    para todos (BDP, ETM y GSDMM tenían cada uno su copia hasta la fase 9)."""
    from lib.nlp_processor.models.base import sin_log

    assert obtener_clase(nombre)()._log is sin_log
