"""El almacén de embeddings (`lib.nlp_processor.embeddings`), con un encoder falso:
calcular, reutilizar, retomar un corte y negarse a mezclar cálculos.
"""

import numpy as np
import pytest

from dobles import EncoderFalso, corpus
from lib.nlp_processor.embeddings import almacen
from lib.nlp_processor.embeddings.almacen import (
    ErrorDeEmbeddings, cargar_embeddings, directorio_compartido, embeddings_para_ids, generar_embeddings,
)

TEXTOS = corpus(25)
IDS = list(range(100, 125))


def test_calcula_y_deja_todo_en_disco(tmp_path):
    encoder = EncoderFalso()
    emb = generar_embeddings(TEXTOS, IDS, tmp_path, encoder, tamano_chunk=10)

    assert emb.emb.shape == (25, 16) and list(emb.ids) == IDS
    assert emb.meta["completo"] and emb.meta["encoder"]["nombre"] == "falso/encoder"
    assert not (tmp_path / almacen.NOMBRE_PROGRESO).exists()
    np.testing.assert_allclose(emb.emb, encoder.encode(TEXTOS), atol=1e-6)


def test_el_mismo_calculo_se_reutiliza_sin_volver_a_embeber(tmp_path):
    generar_embeddings(TEXTOS, IDS, tmp_path, EncoderFalso())
    otro = EncoderFalso()
    generar_embeddings(TEXTOS, IDS, tmp_path, otro)
    assert otro.embebidos == 0


def test_un_corte_se_retoma_desde_el_ultimo_chunk(tmp_path):
    with pytest.raises(KeyboardInterrupt):
        generar_embeddings(TEXTOS, IDS, tmp_path, EncoderFalso(falla_despues_de=10), tamano_chunk=5)
    with pytest.raises(ErrorDeEmbeddings, match="incompletos"):
        cargar_embeddings(tmp_path)

    retoma = EncoderFalso()
    emb = generar_embeddings(TEXTOS, IDS, tmp_path, retoma, tamano_chunk=5)
    assert retoma.embebidos == 15  # sólo lo que faltaba
    np.testing.assert_allclose(emb.emb, EncoderFalso().encode(TEXTOS), atol=1e-6)


@pytest.mark.parametrize("cambio, motivo", [
    ({"ids": list(range(200, 225))}, "otros ids"),
    ({"textos": corpus(25, semilla=1)}, "otros textos"),
    ({"encoder": EncoderFalso(nombre="otro/modelo")}, "otro modelo"),
])
def test_no_mezcla_con_otro_calculo(tmp_path, cambio, motivo):
    generar_embeddings(TEXTOS, IDS, tmp_path, EncoderFalso())
    argumentos = {"textos": TEXTOS, "ids": IDS, "encoder": EncoderFalso(), **cambio}
    with pytest.raises(ErrorDeEmbeddings, match=motivo):
        generar_embeddings(argumentos["textos"], argumentos["ids"], tmp_path, argumentos["encoder"])
    # Con sobrescribir, descarta lo anterior y calcula de nuevo.
    emb = generar_embeddings(argumentos["textos"], argumentos["ids"], tmp_path, argumentos["encoder"],
                             sobrescribir=True)
    assert list(emb.ids) == list(argumentos["ids"])


@pytest.mark.parametrize("textos, ids, motivo", [
    ([], [], "No hay textos"),
    (["a", "b"], [1], "tienen que coincidir"),
    (["a", "b"], [1, 1], "se repiten"),
])
def test_entradas_invalidas(tmp_path, textos, ids, motivo):
    with pytest.raises(ValueError, match=motivo):
        generar_embeddings(textos, ids, tmp_path, EncoderFalso())


def test_un_encoder_que_devuelve_otra_forma_se_rechaza(tmp_path):
    class Roto(EncoderFalso):
        def encode(self, textos):
            return np.zeros((len(textos), 3))
    with pytest.raises(ErrorDeEmbeddings, match="devolvió"):
        generar_embeddings(TEXTOS, IDS, tmp_path, Roto())


def test_cargar_un_directorio_vacio_falla(tmp_path):
    with pytest.raises(ErrorDeEmbeddings, match="No hay embeddings"):
        cargar_embeddings(tmp_path)


def test_embeddings_para_ids_reordena_y_avisa_lo_que_falta(tmp_path):
    emb = generar_embeddings(TEXTOS, IDS, tmp_path, EncoderFalso())
    pedidos = [110, 100, 124]
    np.testing.assert_array_equal(embeddings_para_ids(emb, pedidos), emb.emb[[10, 0, 24]])
    assert embeddings_para_ids(emb, IDS) is emb.emb
    with pytest.raises(ErrorDeEmbeddings):
        embeddings_para_ids(emb, [100, 999])


def test_directorio_compartido_depende_del_calculo(tmp_path):
    base = directorio_compartido(tmp_path, "org/modelo", IDS, TEXTOS)
    assert base == directorio_compartido(tmp_path, "org/modelo", IDS, TEXTOS)
    assert base.name.startswith("org--modelo_")
    distintos = [
        directorio_compartido(tmp_path, "org/otro", IDS, TEXTOS),
        directorio_compartido(tmp_path, "org/modelo", IDS[::-1], TEXTOS),
        directorio_compartido(tmp_path, "org/modelo", IDS, corpus(25, semilla=1)),
        directorio_compartido(tmp_path, "org/modelo", IDS, TEXTOS, largos="promediar"),
    ]
    assert base not in distintos and len(set(distintos)) == 4


# ── SentenceTransformerEncoder, sin bajar el modelo ──────────────────────────

class _SentenceTransformerFalso:
    def __init__(self, nombre, device="cpu"):
        self.max_seq_length = 128
        self._encoder = EncoderFalso(nombre=nombre)

    def encode(self, textos, **kwargs):
        return self._encoder.encode(list(textos))


@pytest.fixture
def sentence_transformers_falso(monkeypatch):
    import sentence_transformers
    monkeypatch.setattr(sentence_transformers, "SentenceTransformer", _SentenceTransformerFalso)


def test_encoder_hf_valida_largos_sin_cargar_nada():
    from lib.nlp_processor.embeddings.encoder_hf import SentenceTransformerEncoder

    with pytest.raises(ValueError, match="largos"):
        SentenceTransformerEncoder("org/modelo", largos="partir")
    encoder = SentenceTransformerEncoder("org/modelo", normalizar=True, max_seq_length=64)
    assert encoder.identidad_sin_cargar() == {"nombre": "org/modelo", "normalizar": True,
                                              "largos": None, "max_seq_length": 64}


def test_encoder_hf_calcula_y_describe(sentence_transformers_falso, tmp_path):
    from lib.nlp_processor.embeddings.encoder_hf import SentenceTransformerEncoder

    encoder = SentenceTransformerEncoder("org/modelo")
    assert encoder.dim == 16
    descripcion = encoder.describir()
    assert descripcion["nombre"] == "org/modelo" and descripcion["dim"] == 16
    emb = generar_embeddings(TEXTOS, IDS, tmp_path, encoder)
    assert emb.emb.shape == (25, 16)
    # Con el cálculo hecho, uno nuevo lo reutiliza sin cargar el modelo.
    otro = SentenceTransformerEncoder("org/modelo")
    generar_embeddings(TEXTOS, IDS, tmp_path, otro)
    assert otro._cargado is None
