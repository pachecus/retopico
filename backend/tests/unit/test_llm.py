"""El modelo de tópicos LLM y sus seis estrategias, con el LLM falso de
`dobles.py` en lugar de HuggingFace o Gemini.

El LLM falso responde como uno obediente (separa fútbol de clima), así que lo
que se prueba es lo que hace el código con las respuestas: armar los tópicos,
asignar, reintentar, guardar y cargar.
"""

import json

import numpy as np
import pytest

from dobles import EncoderFalso, LLMFalso, corpus, prompt_de, tema
from lib.nlp_processor.ejecucion import ejecutar_modelo, separar_config
from lib.nlp_processor.models import llm as modulo_llm
from lib.nlp_processor.models.llm import LLMTopicModel
from lib.nlp_processor.models.llm_estrategias import ESTRATEGIAS

TEXTOS = corpus(24)


def _modelo(estrategia, **params):
    modelo = LLMTopicModel(model="falso", prompt=prompt_de(estrategia), num_topics=2, sample_size=0,
                           lote_descubrimiento=6, lote_asignacion=6, **params)
    modelo._generate = LLMFalso()
    return modelo


def _kwargs(estrategia):
    if ESTRATEGIAS[estrategia].REQUIERE_EMBEDDINGS:
        return {"embeddings": EncoderFalso().encode(TEXTOS)}
    return {}


def _asignaciones_correctas(modelo, matriz):
    """Cada mensaje cae en la columna del tópico de su tema."""
    nombres = [t["name"] for t in modelo.get_topics()]
    assert matriz.shape == (len(TEXTOS), len(nombres))
    assert (matriz.sum(axis=1) == 1).all()  # one-hot
    for texto, fila in zip(TEXTOS, matriz):
        assert nombres[int(fila.argmax())] == tema(texto), texto


@pytest.mark.parametrize("estrategia", sorted(ESTRATEGIAS))
def test_cada_estrategia_descubre_y_asigna(estrategia):
    modelo = _modelo(estrategia)
    modelo.fit(TEXTOS, **_kwargs(estrategia))

    assert {t["name"] for t in modelo.topics_} == {"Fútbol", "Clima"}
    topicos = modelo.get_topics()
    assert topicos[-1]["name"] == "Otros" and topicos[-1]["is_outlier"]
    _asignaciones_correctas(modelo, modelo.transform(TEXTOS, **_kwargs(estrategia)))


@pytest.mark.parametrize("estrategia", sorted(ESTRATEGIAS))
def test_cada_estrategia_se_guarda_y_asigna_igual_al_cargarla(estrategia, tmp_path):
    modelo = _modelo(estrategia)
    modelo.fit(TEXTOS, **_kwargs(estrategia))
    modelo.save(tmp_path / "modelo.pkl")

    cargado = LLMTopicModel.load(tmp_path / "modelo.pkl")
    assert cargado.topics_ == modelo.topics_
    cargado._generate = LLMFalso()
    # Mensajes que no vio al entrenar: asigna de cero, con el LLM o con los centros.
    nuevos = corpus(24, semilla=7)
    kwargs = {"embeddings": EncoderFalso().encode(nuevos)} if ESTRATEGIAS[estrategia].REQUIERE_EMBEDDINGS else {}
    matriz = cargado.transform(nuevos, **kwargs)
    nombres = [t["name"] for t in cargado.get_topics()]
    assert [nombres[int(i)] for i in matriz.argmax(axis=1)] == [tema(t) for t in nuevos]


def test_los_mensajes_vacios_van_a_otros_sin_preguntarle_al_llm():
    modelo = _modelo("lista_fija")
    modelo.fit(TEXTOS)
    pedidos_antes = len(modelo._generate.pedidos)
    matriz = modelo.transform(["", "   "])
    assert (matriz[:, -1] == 1).all()
    assert len(modelo._generate.pedidos) == pedidos_antes


def test_una_respuesta_rota_se_vuelve_a_pedir():
    modelo = _modelo("lista_fija")
    modelo.fit(TEXTOS)
    modelo._generate = LLMFalso(respuestas_rotas=1)
    _asignaciones_correctas(modelo, modelo.transform(TEXTOS))


def test_si_el_llm_nunca_responde_bien_todo_va_a_otros():
    modelo = _modelo("lista_fija")
    modelo.fit(TEXTOS)
    modelo._generate = LLMFalso(respuestas_rotas=1000)
    assert (modelo.transform(TEXTOS)[:, -1] == 1).all()


def test_sin_ningun_topico_el_fit_falla():
    modelo = _modelo("topicgpt")
    modelo._generate = LLMFalso(respuestas_rotas=1000)
    with pytest.raises(RuntimeError, match="tópico"):
        modelo.fit(TEXTOS)


@pytest.mark.parametrize("respuesta, esperado", [
    ('```json\n{"1": 2}\n```', {"1": 2}),
    ('Claro, acá va: {"1": 2} y nada más.', {"1": 2}),
    ('{"1": 2}\n{"2": 0}', {"1": 2, "2": 0}),
    ('[{"1": 2}, {"2": 0}]', {"1": 2, "2": 0}),
    ('[{"name": "A"}, {"name": "B"}]', [{"name": "A"}, {"name": "B"}]),
])
def test_parse_json_tolera_lo_que_devuelven_los_modelos_chicos(respuesta, esperado):
    assert LLMTopicModel._parse_json(respuesta) == esperado


def test_parse_json_sin_json_falla():
    with pytest.raises(ValueError):
        LLMTopicModel._parse_json("no hay nada acá")


def test_una_respuesta_que_repite_la_consigna_se_descarta():
    consigna = "Clasificá cada mensaje en uno de los tópicos de la lista que sigue."
    with pytest.raises(ValueError, match="repite la consigna"):
        LLMTopicModel._reject_echo(consigna + ' {"1": 1}', consigna)
    LLMTopicModel._reject_echo('{"1": 1}', consigna)


@pytest.mark.parametrize("params", [
    {"model": ""},
    {"num_topics": 0},
    {"proveedor": "openai"},
    {"prompt_format": "xml"},
    {"pausa_segundos": -1},
])
def test_parametros_invalidos(params):
    with pytest.raises(ValueError):
        LLMTopicModel(**{"model": "falso", "prompt": prompt_de("lista_fija"), **params})


def test_prompt_que_no_cumple_su_estrategia():
    from lib.prompts_llm import PromptInvalido

    prompt = prompt_de("topicgpt")
    del prompt["fases"]["consolidacion"]
    with pytest.raises(PromptInvalido):
        LLMTopicModel(model="falso", prompt=prompt)


# ── Por `ejecutar_modelo`, como lo corre el orquestador ──────────────────────

@pytest.fixture
def llm_falso_en_huggingface(monkeypatch):
    monkeypatch.setattr(modulo_llm, "HFGenerator", LLMFalso)


@pytest.mark.parametrize("estrategia", ["topicgpt", "agrupar_y_nombrar"])
def test_ejecutar_modelo_entrena_e_infiere(estrategia, tmp_path, llm_falso_en_huggingface):
    from lib.nlp_processor.models.registro import obtener_clase

    params = {"model": "falso", "prompt": prompt_de(estrategia), "num_topics": 2, "sample_size": 0,
              "lote_descubrimiento": 6, "lote_asignacion": 6}
    if ESTRATEGIAS[estrategia].REQUIERE_EMBEDDINGS:
        params["embeddings"] = "falso/encoder"
    hiper, config = separar_config(params)
    ids = list(range(len(TEXTOS)))
    comun = {"config": config, "directorio_embeddings": tmp_path / "emb",
             "crear_encoder": lambda cfg: EncoderFalso(nombre=cfg.modelo),
             "ruta_artefacto": tmp_path / "modelo.pkl"}

    entrenado = ejecutar_modelo(obtener_clase("LLM"), hiper, TEXTOS, ids, entrenar=True, **comun)
    cargado = ejecutar_modelo(obtener_clase("LLM"), hiper, TEXTOS, ids, entrenar=False, **comun)

    nombres = {t["topic_id"]: t["name"] for t in entrenado.topicos}
    assert [nombres[int(i)] for i in entrenado.asignaciones.topic_idx] == [tema(t) for t in TEXTOS]
    np.testing.assert_array_equal(cargado.asignaciones.topic_idx, entrenado.asignaciones.topic_idx)


def test_la_estrategia_con_embeddings_los_exige(tmp_path):
    hiper, config = separar_config({"model": "falso", "prompt": prompt_de("agrupar_y_nombrar")})
    from lib.nlp_processor.models.registro import obtener_clase
    with pytest.raises(ValueError, match="embeddings"):
        ejecutar_modelo(obtener_clase("LLM"), hiper, TEXTOS, list(range(len(TEXTOS))), entrenar=True,
                        ruta_artefacto=tmp_path / "m.pkl", config=config)


# ── Los generadores reales, en lo que no necesita red ────────────────────────

def test_gemini_sin_clave_no_arranca(monkeypatch):
    from lib.nlp_processor.models.llm_gemini import GeminiGenerator

    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    generador = GeminiGenerator("gemini-flash-lite-latest", 100, 0.0, log=None)
    with pytest.raises((RuntimeError, ImportError), match="GEMINI_API_KEY|google-genai"):
        generador.load()


@pytest.mark.parametrize("codigo, permanente", [(400, True), (403, True), (404, True), (429, False),
                                                (500, False), (None, False)])
def test_gemini_distingue_errores_permanentes(codigo, permanente):
    from lib.nlp_processor.models.llm_gemini import _es_permanente

    error = Exception("x")
    error.code = codigo
    assert _es_permanente(error) is permanente


@pytest.mark.parametrize("texto, diaria", [
    ("429 RESOURCE_EXHAUSTED: quota exceeded per day", True),
    ("429 RESOURCE_EXHAUSTED: GenerateRequestsPerDayPerProjectPerModel", True),
    ("429 RESOURCE_EXHAUSTED: per minute", False),
    ("500 internal", False),
])
def test_gemini_reconoce_la_cuota_diaria(texto, diaria):
    from lib.nlp_processor.models.llm_gemini import _es_cuota_diaria

    assert _es_cuota_diaria(Exception(texto)) is diaria


@pytest.mark.parametrize("texto, profundidad, al_cerrar, cortar", [
    ('{"1": 2}', 0, True, True),
    ('{"1": 2', 0, True, False),
    ('{"1": "}"}', 0, True, True),          # la llave dentro del string no cuenta
    ('{"1": 2} y sigo hablando', 0, False, True),
    ('{"1": 2}\n{"2": 0}', 0, False, False),  # varios objetos seguidos: no corta
    ("<think>{</think>", 0, True, False),
])
def test_hf_sabe_cuando_cortar_la_generacion(texto, profundidad, al_cerrar, cortar):
    from lib.nlp_processor.models.llm_hf import _json_done

    assert _json_done(texto, profundidad, al_cerrar) is cortar


def test_hf_arma_la_consigna_con_los_ejemplos():
    from lib.nlp_processor.models.llm_hf import _completion_text, _strip_thinking, _with_examples

    assert _with_examples("Consigna", []) == "Consigna"
    con_ejemplo = _with_examples("Consigna", [("entrada", json.dumps({"1": 1}))])
    assert "Ejemplo 1" in con_ejemplo and "entrada" in con_ejemplo
    assert _completion_text("Consigna", []).endswith("Respuesta:\n{")
    assert _strip_thinking("<think>pienso</think> {\"1\": 1}") == '{"1": 1}'
