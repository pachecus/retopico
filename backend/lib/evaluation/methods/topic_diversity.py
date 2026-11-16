"""
Diversidad de tópicos: qué proporción de las palabras top son distintas entre
todos los tópicos del run.

Es la definición de Dieng et al. (2020): palabras únicas entre las top-N de
todos los tópicos, sobre el total de palabras consideradas. Va de 1/K (todos
los tópicos son iguales) a 1 (ningún tópico comparte palabras con otro).

Las palabras se comparan en minúsculas y sueltas: una frase como "frente
amplio" cuenta como "frente" y "amplio" (ver `Topic.top_words`). El grupo de
mensajes sin tópico (el -1 de BERTopic) no es un tema y no entra en la
cuenta: en `per_topic` queda con cuáles de sus palabras están en el top de
algún tópico.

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
    tops = {id_dt: topic.top_words(top_n) for id_dt, topic in data.topics.items()}
    outliers = {id_dt for id_dt, topic in data.topics.items() if topic.is_outlier}
    real = {id_dt: words for id_dt, words in tops.items() if id_dt not in outliers}

    total_words = sum(len(words) for words in real.values())
    if total_words == 0:
        raise ValueError(f"El run {data.id_r} no tiene palabras de tópicos para evaluar")

    # En cuántos tópicos aparece cada palabra (`top_words` ya no las repite
    # dentro de un mismo tópico).
    topics_per_word = Counter(w for words in real.values() for w in words)
    unique_words = len(topics_per_word)

    per_topic = {}
    for id_dt, words in tops.items():
        # Para un tópico, compartida es la que está en algún otro; para el
        # grupo sin tópico, la que está en el top de alguno.
        others = 0 if id_dt in outliers else 1
        shared = [w for w in words if topics_per_word[w] > others]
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
            "topics": len(real),
        },
        "per_topic": per_topic,
        "detail": {"most_shared": most_shared, "outliers": sorted(outliers)},
    }
