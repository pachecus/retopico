"""
Diversidad de tópicos: qué proporción de las palabras top son distintas entre
todos los tópicos del run.

Es la definición de Dieng et al. (2020): palabras únicas entre las top-N de
todos los tópicos, sobre el total de palabras consideradas. Va de 1/K (todos
los tópicos son iguales) a 1 (ningún tópico comparte palabras con otro).

Un valor bajo dice que los tópicos se pisan: en los primeros runs de BTM
"gente", "años" y "mas" aparecen en casi todos. Es barata (sólo necesita las
palabras) y sirve para comparar el mismo modelo con dos pipelines distintos.
"""

from collections import Counter

from ..input import EvaluationInput
from . import method

# Cuántas palabras compartidas se listan en `detail`: alcanza para ver cuáles
# son las que se repiten sin volcar el vocabulario entero.
MOST_SHARED = 15


@method("topic_diversity", requires={"topics"}, params={"top_n": 10})
def topic_diversity(data: EvaluationInput, params: dict) -> dict:
    top_n = params["top_n"]
    tops = {id_dt: topic.words[:top_n] for id_dt, topic in data.topics.items()}

    total_words = sum(len(words) for words in tops.values())
    if total_words == 0:
        raise ValueError(f"El run {data.id_r} no tiene palabras de tópicos para evaluar")

    # En cuántos tópicos aparece cada palabra. `set` por tópico: una palabra
    # repetida dentro del mismo tópico no lo vuelve "compartido".
    topics_per_word = Counter(w for words in tops.values() for w in set(words))
    unique_words = len(topics_per_word)

    per_topic = {}
    for id_dt, words in tops.items():
        shared = [w for w in words if topics_per_word[w] > 1]
        per_topic[id_dt] = {
            "exclusive_words": len(words) - len(shared),
            "shared_words": shared,
        }

    most_shared = [
        {"word": w, "topics": n}
        for w, n in topics_per_word.most_common(MOST_SHARED)
        if n > 1
    ]

    return {
        "global": {
            "value": round(unique_words / total_words, 4),
            "unique_words": unique_words,
            "total_words": total_words,
            "topics": len(tops),
        },
        "per_topic": per_topic,
        "detail": {"most_shared": most_shared},
    }
