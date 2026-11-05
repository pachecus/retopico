"""
Similitud entre tópicos: cuánto se parecen dos tópicos mirando sus palabras y
el peso que cada una tiene en ellos.

Cada tópico es un vector con el peso de sus top-N palabras, y la similitud de
un par es el coseno entre los dos vectores: 0 si no comparten ninguna palabra,
1 si tienen las mismas con los mismos pesos relativos.

Es la versión con pesos de `topic_diversity`. Aquella cuenta cuántas palabras
se repiten en el run; esta dice qué tópicos se pisan entre sí y cuánto, y una
palabra compartida cuenta según lo importante que sea en cada uno: compartir
la primera palabra no es lo mismo que compartir la décima.

El coseno no depende de la escala, así que no importa que los pesos sean
P(w|z) en BTM y c-TF-IDF en BERTopic: se compara el reparto dentro de cada
tópico. Lo que sí cambia entre modelos es qué palabras llegan al top (c-TF-IDF
ya castiga las que están en todos lados), así que sirve para comparar runs del
mismo modelo más que modelos entre sí.

Sólo ve las top-N palabras guardadas: dos tópicos que se parecen en el resto
de la distribución dan 0. Las compara en minúsculas y sueltas: una frase como
"frente amplio" entra como "frente" y "amplio", cada una con el peso de la
frase (ver `Topic.top_weights`).

Quedan afuera el tópico de mensajes sin tópico (el -1 de BERTopic), que no es
un tema, y los que no tienen pesos (los guardados antes de `keywords_dt`).
"""

import math
from itertools import combinations

from ..input import EvaluationInput
from . import method

# Cuántos pares se listan en `detail`: alcanza para ver cuáles tópicos se pisan
# sin volcar la matriz entera.
MOST_SIMILAR = 10


def _norm(weights: dict[str, float]) -> float:
    return math.sqrt(sum(w * w for w in weights.values()))


@method("topic_similarity", requires={"topics"}, params={"top_n": 10})
def topic_similarity(data: EvaluationInput, params: dict) -> dict:
    top_n = params["top_n"]

    vectors: dict[int, dict[str, float]] = {}
    outliers: list[int] = []
    without_weights: list[int] = []
    for id_dt, topic in data.topics.items():
        weights = topic.top_weights(top_n)
        if topic.is_outlier:
            outliers.append(id_dt)
        # Con todos los pesos en cero no hay vector que comparar.
        elif not weights or _norm(weights) == 0:
            without_weights.append(id_dt)
        else:
            vectors[id_dt] = weights

    if len(vectors) < 2:
        raise ValueError(
            f"El run {data.id_r} tiene {len(vectors)} tópicos con pesos: "
            "hacen falta al menos dos para compararlos"
        )

    norms = {id_dt: _norm(weights) for id_dt, weights in vectors.items()}
    pairs = []
    for a, b in combinations(vectors, 2):
        shared = [w for w in vectors[a] if w in vectors[b]]
        dot = sum(vectors[a][w] * vectors[b][w] for w in shared)
        pairs.append({
            "a": a,
            "b": b,
            "value": round(dot / (norms[a] * norms[b]), 4),
            "shared_words": shared,
        })

    # Para cada tópico, sus similitudes con todos los demás.
    neighbours: dict[int, list[tuple[float, int, list[str]]]] = {i: [] for i in vectors}
    for pair in pairs:
        neighbours[pair["a"]].append((pair["value"], pair["b"], pair["shared_words"]))
        neighbours[pair["b"]].append((pair["value"], pair["a"], pair["shared_words"]))

    per_topic = {}
    for id_dt in data.topics:
        if id_dt not in vectors:
            per_topic[id_dt] = {"value": None, "nearest": None, "mean": None, "shared_words": []}
            continue
        value, nearest, shared = max(neighbours[id_dt], key=lambda n: n[0])
        per_topic[id_dt] = {
            # La similitud con el tópico que más se le parece: es la que dice
            # si este tópico está repetido.
            "value": value,
            "nearest": nearest if value > 0 else None,
            "mean": round(sum(n[0] for n in neighbours[id_dt]) / len(neighbours[id_dt]), 4),
            "shared_words": shared if value > 0 else [],
        }

    values = [pair["value"] for pair in pairs]
    nearest_values = [per_topic[id_dt]["value"] for id_dt in vectors]
    most_similar = sorted(
        (pair for pair in pairs if pair["value"] > 0),
        key=lambda pair: pair["value"], reverse=True,
    )[:MOST_SIMILAR]

    return {
        "global": {
            # Promedio sobre todos los pares. Con muchos tópicos se diluye:
            # `mean_nearest` y `max` muestran si hay tópicos repetidos.
            "value": round(sum(values) / len(values), 4),
            "mean_nearest": round(sum(nearest_values) / len(nearest_values), 4),
            "max": max(values),
            "pairs": len(pairs),
            "pairs_overlapping": sum(1 for v in values if v > 0),
            "topics": len(vectors),
            "topics_skipped": len(data.topics) - len(vectors),
        },
        "per_topic": per_topic,
        "detail": {
            "most_similar": most_similar,
            "skipped": {
                "outliers": sorted(outliers),
                "without_weights": sorted(without_weights),
            },
        },
    }
