"""
Coherencia de tópicos: si las palabras top de cada tópico aparecen juntas en
los mensajes del run.

Se calcula con `CoherenceModel` de gensim, usando como corpus de referencia
los mismos textos limpios que vio el modelo (coherencia intrínseca). Tres
variantes:

- `coherence_npmi`: promedio de la NPMI entre pares de palabras del tópico
  (Bouma, 2009; Aletras y Stevenson, 2013). Va de -1 (nunca aparecen juntas)
  a 1 (siempre juntas); 0 es lo que daría el azar. Es la recomendada.
- `coherence_cv`: la C_V de Röder et al. (2015), entre 0 y 1. Es la que mejor
  correlacionó con el juicio humano en ese trabajo, pero es más lenta y menos
  fácil de interpretar. Sirve para contrastar con la NPMI.
- `coherence_npmi_weighted`: la misma NPMI, pero cada par pesa según el peso
  que el modelo le dio a sus dos palabras. En la común, la décima palabra
  cuenta igual que la primera; acá un tópico es coherente si lo son las
  palabras que más lo definen. Guarda también el promedio sin pesos sobre los
  mismos tópicos, para ver cuánto cambia.

Textos y palabras se comparan en minúsculas (ver `tokenize`), y en palabras
sueltas: una frase como "frente amplio" entra como "frente" y "amplio" (ver
`Topic.top_words`). El grupo de mensajes sin tópico (el -1 de BERTopic) no es
un tema: en `coherence_npmi` y `coherence_cv` se mide igual, para poder
mirarlo, pero no entra en el valor global; `coherence_npmi_weighted` lo
saltea.

Mide la calidad de los tópicos, no de la asignación de mensajes: para eso está
`assignment_coverage`. Se lee junto con `topic_diversity`, porque un modelo
puede sacar buena coherencia repitiendo las mismas palabras en todos los
tópicos.

No hay un umbral absoluto de "bueno": sirve para comparar runs sobre el mismo
corpus (otro K, otro pipeline, otro modelo).
"""

import math
from itertools import combinations

from ..input import EvaluationInput, tokenize
from . import method

# Cuántos tópicos se listan en `detail` como los peores: alcanza para saber
# cuáles mirar sin repetir `per_topic` entero.
WORST = 5


def _round(value: float) -> float | None:
    """Redondea, o None si gensim devolvió NaN/inf: pasa con C_V cuando un
    tópico queda con vectores de contexto en cero, y NaN no se puede guardar
    como JSON."""
    return round(float(value), 4) if math.isfinite(value) else None


@method("coherence_npmi", requires={"topics", "texts"},
        params={"measure": "c_npmi", "top_n": 10})
@method("coherence_cv", requires={"topics", "texts"},
        params={"measure": "c_v", "top_n": 10})
def coherence(data: EvaluationInput, params: dict) -> dict:
    # Import acá y no arriba: gensim tarda en cargar y sólo lo necesita este
    # método. El registro de métodos se importa entero al arrancar.
    from gensim.corpora import Dictionary
    from gensim.models.coherencemodel import CoherenceModel

    measure, top_n = params["measure"], params["top_n"]

    texts = [tokens for tokens in (tokenize(t) for t in data.texts.values()) if tokens]
    if not texts:
        raise ValueError(f"El run {data.id_r} no tiene textos para medir coherencia")
    dictionary = Dictionary(texts)

    # Las palabras que no están en el vocabulario se descartan antes: gensim
    # las saltea en silencio, y si no queda ninguna lanza un error poco claro.
    # Que haya alguna fuera del vocabulario es raro y conviene verlo: suele
    # ser una palabra cortada o un pipeline distinto al del modelo.
    evaluable: dict[int, list[str]] = {}
    out_of_vocabulary: dict[str, list[str]] = {}
    skipped: list[int] = []
    outliers = {id_dt for id_dt, topic in data.topics.items() if topic.is_outlier}
    for id_dt, topic in data.topics.items():
        top = topic.top_words(top_n)
        known = [w for w in top if w in dictionary.token2id]
        missing = [w for w in top if w not in dictionary.token2id]
        if missing:
            out_of_vocabulary[str(id_dt)] = missing
        # Con menos de dos palabras no hay pares que medir.
        if len(known) >= 2:
            evaluable[id_dt] = known
        else:
            skipped.append(id_dt)

    if not evaluable:
        raise ValueError(
            f"Ningún tópico del run {data.id_r} tiene dos palabras dentro del vocabulario"
        )

    ids = list(evaluable)
    model = CoherenceModel(
        topics=[evaluable[i] for i in ids],
        texts=texts,
        dictionary=dictionary,
        coherence=measure,
        topn=top_n,
        # Un solo proceso: corre dentro del orquestador, al lado de otros jobs,
        # y el default de gensim toma todos los núcleos menos uno.
        processes=1,
    )
    scores = {id_dt: _round(s) for id_dt, s in zip(ids, model.get_coherence_per_topic())}

    # El grupo sin tópico queda con su valor en `per_topic`, pero afuera del
    # global y de los peores: no es un tema, y sus palabras son las de los
    # mensajes que el modelo no pudo agrupar.
    of_topics = {id_dt: s for id_dt, s in scores.items()
                 if s is not None and id_dt not in outliers}
    valid = list(of_topics.values())
    if not valid:
        raise ValueError(f"gensim no devolvió ningún valor finito de {measure} para el run {data.id_r}")

    per_topic = {
        id_dt: {"value": scores.get(id_dt), "words": evaluable.get(id_dt, [])}
        for id_dt in data.topics
    }
    worst = sorted((s, id_dt) for id_dt, s in of_topics.items())[:WORST]

    return {
        "global": {
            # Promedio simple: cada tópico pesa lo mismo, sea grande o chico.
            "value": round(sum(valid) / len(valid), 4),
            "min": min(valid),
            "max": max(valid),
            "topics": len(valid),
            "topics_skipped": len(data.topics) - len(outliers) - len(valid),
            "documents": len(texts),
        },
        "per_topic": per_topic,
        "detail": {
            "worst": [{"id_dt": id_dt, "value": s} for s, id_dt in worst],
            "skipped": sorted(skipped),
            "outliers": sorted(outliers),
            "out_of_vocabulary": out_of_vocabulary,
        },
    }


@method("coherence_npmi_weighted", requires={"topics", "texts"},
        params={"measure": "c_npmi", "top_n": 10})
def weighted_coherence(data: EvaluationInput, params: dict) -> dict:
    from gensim.corpora import Dictionary
    from gensim.models.coherencemodel import CoherenceModel

    measure, top_n = params["measure"], params["top_n"]

    texts = [tokens for tokens in (tokenize(t) for t in data.texts.values()) if tokens]
    if not texts:
        raise ValueError(f"El run {data.id_r} no tiene textos para medir coherencia")
    dictionary = Dictionary(texts)

    # Mismo descarte que en `coherence`, más dos motivos propios: el tópico de
    # mensajes sin tópico (no es un tema) y los que no tienen pesos.
    evaluable: dict[int, dict[str, float]] = {}
    out_of_vocabulary: dict[str, list[str]] = {}
    outliers: list[int] = []
    without_weights: list[int] = []
    few_words: list[int] = []
    for id_dt, topic in data.topics.items():
        if topic.is_outlier:
            outliers.append(id_dt)
            continue
        weights = topic.top_weights(top_n)
        if not weights:
            without_weights.append(id_dt)
            continue
        known = {w: p for w, p in weights.items() if w in dictionary.token2id}
        missing = [w for w in weights if w not in dictionary.token2id]
        if missing:
            out_of_vocabulary[str(id_dt)] = missing
        if len(known) >= 2:
            evaluable[id_dt] = known
        else:
            few_words.append(id_dt)

    if not evaluable:
        raise ValueError(
            f"Ningún tópico del run {data.id_r} tiene pesos y dos palabras dentro del vocabulario"
        )

    # gensim sólo devuelve el promedio de cada tópico, no el valor de cada
    # par. Se le pasa cada par como un "tópico" de dos palabras: su coherencia
    # es la NPMI de ese par, y el corpus se recorre una sola vez para todos.
    pairs = [(id_dt, a, b) for id_dt, known in evaluable.items()
             for a, b in combinations(known, 2)]
    model = CoherenceModel(
        topics=[[a, b] for _, a, b in pairs],
        texts=texts,
        dictionary=dictionary,
        coherence=measure,
        topn=2,
        processes=1,
    )
    pair_scores: dict[int, list[tuple[float, float]]] = {id_dt: [] for id_dt in evaluable}
    for (id_dt, a, b), score in zip(pairs, model.get_coherence_per_topic()):
        if math.isfinite(score):
            known = evaluable[id_dt]
            # Un peso negativo no tiene sentido como importancia: cuenta cero.
            pair_scores[id_dt].append((float(score), max(known[a], 0.0) * max(known[b], 0.0)))

    weighted: dict[int, float] = {}
    unweighted: dict[int, float] = {}
    for id_dt, scores in pair_scores.items():
        total = sum(weight for _, weight in scores)
        # Sin peso entre los pares (una sola palabra con peso) no hay promedio
        # ponderado que sacar.
        if total > 0:
            weighted[id_dt] = round(sum(s * weight for s, weight in scores) / total, 4)
            unweighted[id_dt] = round(sum(s for s, _ in scores) / len(scores), 4)

    if not weighted:
        raise ValueError(f"gensim no devolvió ningún valor finito de {measure} para el run {data.id_r}")

    per_topic = {
        id_dt: {
            "value": weighted.get(id_dt),
            "unweighted": unweighted.get(id_dt),
            "words": list(evaluable.get(id_dt, {})),
        }
        for id_dt in data.topics
    }
    worst = sorted((s, id_dt) for id_dt, s in weighted.items())[:WORST]
    values = list(weighted.values())

    return {
        "global": {
            "value": round(sum(values) / len(values), 4),
            # La NPMI sin pesos sobre estos mismos tópicos. No es la de
            # `coherence_npmi` si el run tiene tópicos que acá se saltean.
            "unweighted": round(sum(unweighted.values()) / len(unweighted), 4),
            "min": min(values),
            "max": max(values),
            "topics": len(values),
            "topics_skipped": len(data.topics) - len(values),
            "documents": len(texts),
        },
        "per_topic": per_topic,
        "detail": {
            "worst": [{"id_dt": id_dt, "value": s} for s, id_dt in worst],
            "skipped": {
                "outliers": sorted(outliers),
                "without_weights": sorted(without_weights),
                "few_words": sorted(few_words),
            },
            "out_of_vocabulary": out_of_vocabulary,
        },
    }
