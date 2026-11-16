"""BERTopic y el ETM, a través de `ejecutar_modelo` como los usa el orquestador,
sin bajar nada: BERTopic con el encoder falso de `dobles.py` y el ETM con vectores
de palabras chicos escritos en el momento.
"""

import numpy as np
import pytest

from dobles import EncoderFalso, corpus, tema
from lib.nlp_processor.ejecucion import ejecutar_modelo, ruta_artefacto, separar_config
from lib.nlp_processor.models.registro import obtener_clase

pytestmark = pytest.mark.lento

TEXTOS = corpus(60)
IDS = list(range(1000, 1060))


def _correr(nombre, params, tmp_path, *, entrenar=True, encoder=None):
    clase = obtener_clase(nombre)
    hiper, config = separar_config(params)
    return ejecutar_modelo(
        clase, hiper, TEXTOS, IDS, entrenar=entrenar, ruta_artefacto=ruta_artefacto(tmp_path, 1, clase),
        config=config, directorio_embeddings=tmp_path / "embeddings",
        crear_encoder=lambda cfg: encoder or EncoderFalso(nombre=cfg.modelo),
    )


def _cada_topico_es_de_un_solo_tema(resultado):
    """Los mensajes de cada tópico (sin contar el grupo sin tópico) son todos del mismo tema."""
    por_topico = {}
    for texto, topico in zip(TEXTOS, resultado.asignaciones.topic_idx):
        if topico != -1:
            por_topico.setdefault(int(topico), set()).add(tema(texto))
    assert len(por_topico) >= 2, por_topico
    assert all(len(temas) == 1 for temas in por_topico.values()), por_topico


# ── BERTopic ─────────────────────────────────────────────────────────────────

PARAMS_BERTOPIC = {"embeddings": "falso/encoder", "n_neighbors": 5, "n_components": 2,
                   "min_cluster_size": 5, "top_n_words": 5, "seed": 42}


def test_bertopic_separa_los_dos_temas(tmp_path):
    resultado = _correr("BERTopic", PARAMS_BERTOPIC, tmp_path)
    _cada_topico_es_de_un_solo_tema(resultado)
    reales = [t for t in resultado.topicos if not t.get("is_outlier")]
    assert all(t["words"] for t in reales)
    # Los embeddings quedaron en disco para la próxima corrida.
    assert any((tmp_path / "embeddings").rglob("emb.npy"))


@pytest.mark.xfail(strict=True, reason=(
    "Con numpy 1.26.4 (el del orquestador de procesamiento y de esta imagen), un BERTopic cargado "
    "de disco deja mensajes en -1 al inferir. Con numpy 2 no pasa. Rareza conocida: ver PLAN_REFACTOR.md"))
def test_bertopic_cargado_asigna_por_similitud(tmp_path):
    entrenado = _correr("BERTopic", PARAMS_BERTOPIC, tmp_path)
    cargado = _correr("BERTopic", PARAMS_BERTOPIC, tmp_path, entrenar=False)
    # El cargado no tiene HDBSCAN: asigna cada mensaje al centroide más cercano
    # (coseno) y no deja outliers. Si un tema quedó partido en varios tópicos, el
    # más cercano puede ser otro del mismo tema: no tiene que coincidir tópico a
    # tópico, pero sí caer siempre en un tópico de su tema.
    assert (cargado.asignaciones.topic_idx != -1).all()
    temas = {}
    for texto, k in zip(TEXTOS, entrenado.asignaciones.topic_idx):
        if k != -1:
            temas.setdefault(int(k), set()).add(tema(texto))
    assert all(temas[int(k)] == {tema(texto)} for texto, k in zip(TEXTOS, cargado.asignaciones.topic_idx))
    asignados = entrenado.asignaciones.topic_idx != -1
    assert (cargado.asignaciones.topic_idx[asignados] == entrenado.asignaciones.topic_idx[asignados]).mean() >= 0.9


def test_bertopic_reutiliza_los_embeddings_entre_corridas(tmp_path):
    _correr("BERTopic", PARAMS_BERTOPIC, tmp_path)
    segundo = EncoderFalso(nombre="falso/encoder")
    _correr("BERTopic", PARAMS_BERTOPIC, tmp_path / "otra", encoder=segundo)
    assert segundo.embebidos == 60  # otra carpeta: calcula
    tercero = EncoderFalso(nombre="falso/encoder")
    _correr("BERTopic", PARAMS_BERTOPIC, tmp_path, encoder=tercero)
    assert tercero.embebidos == 0  # misma carpeta y mismos textos: reutiliza


def test_bertopic_sin_embeddings_no_arranca(tmp_path):
    with pytest.raises(ValueError, match="necesita embeddings"):
        _correr("BERTopic", {k: v for k, v in PARAMS_BERTOPIC.items() if k != "embeddings"}, tmp_path)


@pytest.mark.parametrize("params", [{"min_cluster_size": 1}, {"min_samples": -1}, {"nr_topics": 1},
                                    {"nr_topics": "muchos"}])
def test_bertopic_rechaza_hiperparametros_invalidos(params):
    with pytest.raises(ValueError):
        obtener_clase("BERTopic")(**params)


# ── ETM ──────────────────────────────────────────────────────────────────────

PARAMS_ETM = {"num_topics": 2, "epochs": 30, "batch_size": 20, "t_hidden_size": 16, "rho_size": 8,
              "min_df": 1, "max_df": 0.9, "top_n_words": 5, "seed": 42}


@pytest.fixture
def vectores(tmp_path, monkeypatch):
    """Un archivo de vectores de palabras (formato texto de fastText) en un
    `DIRECTORIO_VECTORES` de prueba: el real no se versiona y pesa GB."""
    from lib.nlp_processor.models import etm

    monkeypatch.setattr(etm, "DIRECTORIO_VECTORES", tmp_path / "vectores")
    (tmp_path / "vectores").mkdir()
    palabras = sorted({p for t in TEXTOS for p in t.split()})
    lineas = [f"{len(palabras)} 8"] + [
        " ".join([p, *(f"{x:.4f}" for x in EncoderFalso._vector(p, 8))]) for p in palabras]
    (tmp_path / "vectores" / "prueba.vec").write_text("\n".join(lineas) + "\n", encoding="utf-8")
    return "prueba.vec"


@pytest.mark.parametrize("origen", ["aprendidos", "skipgram", "archivo"])
def test_etm_entrena_guarda_y_carga(tmp_path, vectores, origen):
    params = {**PARAMS_ETM, "embeddings_palabras": origen}
    if origen == "archivo":
        params["vectores_archivo"] = vectores
    if origen == "skipgram":
        params["skipgram_epocas"] = 5
    entrenado = _correr("ETM", params, tmp_path)

    assert len(entrenado.asignaciones) == 60
    reales = [t for t in entrenado.topicos if not t.get("is_outlier")]
    assert len(reales) == 2 and all(len(t["words"]) == 5 for t in reales)
    assert (tmp_path / "modelo_1").is_dir()  # se guarda en un directorio, no en un .pkl

    # Inferir con el guardado da lo mismo: θ = softmax(μ), sin muestrear.
    cargado = _correr("ETM", params, tmp_path, entrenar=False)
    np.testing.assert_array_equal(cargado.asignaciones.topic_idx, entrenado.asignaciones.topic_idx)


def test_etm_aprende_los_dos_temas(tmp_path):
    resultado = _correr("ETM", {**PARAMS_ETM, "epochs": 150}, tmp_path)
    _cada_topico_es_de_un_solo_tema(resultado)


def test_etm_toma_la_dimension_del_archivo_de_vectores(tmp_path, vectores):
    params = {**PARAMS_ETM, "rho_size": 4, "embeddings_palabras": "archivo", "vectores_archivo": vectores,
              "vectores_faltantes": "descartar"}
    _correr("ETM", params, tmp_path)
    assert obtener_clase("ETM").load(tmp_path / "modelo_1").rho_size == 8


def test_etm_con_un_archivo_sin_ninguna_palabra_falla(tmp_path, vectores):
    (tmp_path / "vectores" / "ajeno.vec").write_text("2 8\nhello " + "0.1 " * 8 + "\nworld " + "0.2 " * 8,
                                                      encoding="utf-8")
    with pytest.raises(ValueError, match="Ninguna"):
        _correr("ETM", {**PARAMS_ETM, "embeddings_palabras": "archivo", "vectores_archivo": "ajeno.vec"},
                tmp_path)


@pytest.mark.parametrize("params", [
    {"embeddings_palabras": "archivo"},
    {"embeddings_palabras": "glove"},
    {"optimizer": "lbfgs"},
    {"theta_act": "glu"},
])
def test_etm_rechaza_configuraciones_invalidas(params):
    with pytest.raises(ValueError):
        obtener_clase("ETM")(**params)


def test_etm_archivo_de_vectores_inexistente(tmp_path, vectores):
    with pytest.raises(FileNotFoundError):
        _correr("ETM", {**PARAMS_ETM, "embeddings_palabras": "archivo", "vectores_archivo": "no.vec"},
                tmp_path)
