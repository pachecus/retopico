"""
Coherencia de tópicos: si las palabras top de cada tópico aparecen juntas en
los mensajes del run.

Se calcula con `CoherenceModel` de gensim, usando como corpus de referencia
los mismos textos limpios que vio el modelo (coherencia intrínseca). Dos
variantes:

- `coherence_npmi`: promedio de la NPMI entre pares de palabras del tópico
  (Bouma, 2009; Aletras y Stevenson, 2013). Va de -1 (nunca aparecen juntas)
  a 1 (siempre juntas); 0 es lo que daría el azar. Es la recomendada.
- `coherence_cv`: la C_V de Röder et al. (2015), entre 0 y 1. Es la que mejor
  correlacionó con el juicio humano en ese trabajo, pero es más lenta y menos
  fácil de interpretar. Sirve para contrastar con la NPMI.

Mide la calidad de los tópicos, no de la asignación de mensajes: para eso está
`assignment_coverage`. Se lee junto con `topic_diversity`, porque un modelo
puede sacar buena coherencia repitiendo las mismas palabras en todos los
tópicos.

No hay un umbral absoluto de "bueno": sirve para comparar runs sobre el mismo
corpus (otro K, otro pipeline, otro modelo).
"""

import math

from ..input import EvaluationInput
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

    # Los textos ya vienen limpios con el pipeline del run, así que partir por
    # espacios da los mismos tokens que vio el modelo.
    texts = [tokens for tokens in (t.split() for t in data.texts.values()) if tokens]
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
    for id_dt, words in data.topics.items():
        top = words[:top_n]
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

    valid = [s for s in scores.values() if s is not None]
    if not valid:
        raise ValueError(f"gensim no devolvió ningún valor finito de {measure} para el run {data.id_r}")

    per_topic = {
        id_dt: {"value": scores.get(id_dt), "words": evaluable.get(id_dt, [])}
        for id_dt in data.topics
    }
    worst = sorted((s, id_dt) for id_dt, s in scores.items() if s is not None)[:WORST]

    return {
        "global": {
            # Promedio simple: cada tópico pesa lo mismo, sea grande o chico.
            "value": round(sum(valid) / len(valid), 4),
            "min": min(valid),
            "max": max(valid),
            "topics": len(valid),
            "topics_skipped": len(data.topics) - len(valid),
            "documents": len(texts),
        },
        "per_topic": per_topic,
        "detail": {
            "worst": [{"id_dt": id_dt, "value": s} for s, id_dt in worst],
            "skipped": sorted(skipped),
            "out_of_vocabulary": out_of_vocabulary,
        },
    }
