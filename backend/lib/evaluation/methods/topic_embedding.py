"""
Ubicación de los tópicos en un espacio de embeddings común a todos los runs.

Cada tópico es el promedio de los embeddings de sus top-N palabras, ponderado
por el peso de cada una en el tópico y normalizado a norma 1. Como todos los
modelos guardan palabras con pesos, el mismo cálculo sirve para BTM, BERTopic,
el ETM, LDA, GSDMM y BDP, y deja a los tópicos de runs distintos en el mismo
espacio: la página de comparación los proyecta juntos a 2D o 3D.

No es una métrica: no tiene un valor global que comparar. Guarda un vector por
tópico en `per_topic`.

El espacio propio de cada modelo no sirve para esto: BERTopic promedia
embeddings de mensajes, el ETM usa sus propios embeddings de palabras y los
demás, una distribución sobre el vocabulario de cada run.

Hay una variante por modelo de embeddings, con el modelo fijo en `params`
(`evaluation_method` no tiene columna de parámetros, ver "Variantes" en el
README). Cada una tiene su `id_em`, así que los vectores de modelos distintos
conviven en el mismo run. El modelo se carga una vez por proceso y queda en la
caché de HuggingFace del orquestador.

Las palabras se embeben sueltas, sin contexto: "banco" es el mismo vector en un
tópico de finanzas y en uno de plazas.

Quedan afuera el tópico de mensajes sin tópico (el -1 de BERTopic), que no es un
tema, y los que no tienen ninguna palabra.
"""

import math

from ..input import EvaluationInput
from . import method

MINILM = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
MPNET = "sentence-transformers/paraphrase-multilingual-mpnet-base-v2"

# Decimales de cada componente: con 768 dimensiones y 200 tópicos el resultado
# ya pesa más de 1 MB, y la ficha del run viaja con él.
DECIMALS = 4

# Un encoder por modelo y por proceso: cargar uno tarda varios segundos.
_encoders: dict = {}


def _encoder(name: str):
    if name not in _encoders:
        # Acá y no arriba: registrar los métodos al arrancar no tiene que
        # cargar torch.
        from lib.nlp_processor import SentenceTransformerEncoder
        _encoders[name] = SentenceTransformerEncoder(name, normalizar=True)
    return _encoders[name]


def _normalize(vector: list[float]) -> list[float]:
    norm = math.sqrt(sum(x * x for x in vector))
    return [x / norm for x in vector] if norm else vector


@method("topic_embedding_minilm", requires={"topics"}, params={"model": MINILM, "top_n": 10})
@method("topic_embedding_mpnet", requires={"topics"}, params={"model": MPNET, "top_n": 10})
def topic_embedding(data: EvaluationInput, params: dict) -> dict:
    top_n = params["top_n"]

    weights: dict[int, dict[str, float]] = {}
    outliers: list[int] = []
    without_words: list[int] = []
    for id_dt, topic in data.topics.items():
        if topic.is_outlier:
            outliers.append(id_dt)
            continue
        top = topic.top_weights(top_n)
        # Sin pesos (los guardados antes de `keywords_dt`), todas pesan igual.
        if not top or not any(w > 0 for w in top.values()):
            top = dict.fromkeys(topic.top_words(top_n), 1.0)
        if not top:
            without_words.append(id_dt)
            continue
        weights[id_dt] = top

    if not weights:
        raise ValueError(f"El run {data.id_r} no tiene tópicos con palabras para ubicar")

    encoder = _encoder(params["model"])
    words = sorted({word for top in weights.values() for word in top})
    embedded = dict(zip(words, encoder.encode(words).tolist()))

    per_topic = {}
    for id_dt, top in weights.items():
        # Los pesos negativos no dicen nada útil acá: cuentan como cero.
        positive = {w: max(v, 0.0) for w, v in top.items()}
        total = sum(positive.values()) or 1.0
        vector = [0.0] * encoder.dim
        for word, weight in positive.items():
            for i, x in enumerate(embedded[word]):
                vector[i] += weight / total * x
        per_topic[id_dt] = {
            "vector": [round(x, DECIMALS) for x in _normalize(vector)],
            "words": list(top),
        }

    return {
        "global": {
            "model": params["model"],
            "dim": encoder.dim,
            "topics": len(per_topic),
            "topics_skipped": len(data.topics) - len(per_topic),
        },
        "per_topic": per_topic,
        "detail": {
            "skipped": {"outliers": sorted(outliers), "without_words": sorted(without_words)},
        },
    }
