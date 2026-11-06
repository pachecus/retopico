"""Log-odds con prior informativo: las palabras más distintivas de cada grupo.

Monroe, Colaresi y Quinn (2008), *Fightin' Words*. Para cada grupo y cada
palabra se compara el log-odds de la palabra dentro del grupo contra el resto
de los grupos, suavizado con un prior de Dirichlet proporcional a la frecuencia
de la palabra en todo el corpus, y se divide por su desvío: queda un z-score.

- Las palabras de función ("que", "de") quedan cerca de 0, porque aparecen en la
  misma proporción en todos los grupos. No hacen falta stopwords: el vocabulario
  es el del pipeline, sin sacar ni agregar nada.
- Una palabra rara que aparece un par de veces no gana por azar: el desvío la
  frena.

Lo usa `LLMTopicModel` con ``palabras_clave="log_odds"``: el LLM nombra y asigna,
y las palabras clave salen de los mensajes que quedaron en cada tópico.

Se eligió sobre c-TF-IDF (BERTopic) probando con la asignación real de un run:
con pocos grupos, el IDF casi no castiga las palabras de función, que ganan por
frecuencia si no se sacan con una lista de stopwords.
"""

from __future__ import annotations

from typing import Sequence

import numpy as np

# Solo palabras de dos letras o más, sin dígitos ni guiones bajos: deja afuera
# los números y las etiquetas del preprocesamiento (`etq_num`, `etq_fecha`...).
PATRON_PALABRA = r"(?u)\b[^\W\d_]{2,}\b"

# Tamaño del prior, como fracción de las palabras del corpus. Más grande suaviza
# más y favorece las palabras frecuentes; más chico, las raras.
PRIOR = 0.01


def log_odds_keywords(groups: Sequence[Sequence[str]], top_n: int) -> list[list[tuple[str, float]]]:
    """Las `top_n` palabras de cada grupo, con su z-score, de mayor a menor.

    Args:
        groups: Los textos de cada grupo. Un grupo vacío da una lista vacía, pero
            sus palabras cuentan igual como "el resto" de los demás.
        top_n: Cuántas palabras por grupo.

    Returns:
        Una lista por grupo, en el mismo orden. Solo entran las palabras más
        frecuentes en el grupo que en el resto (z-score positivo).
    """
    from sklearn.feature_extraction.text import CountVectorizer

    documents = [" ".join(texts) for texts in groups]
    vectorizer = CountVectorizer(token_pattern=PATRON_PALABRA)
    try:
        counts = vectorizer.fit_transform(documents).astype(float).toarray()
    except ValueError:
        # Sin vocabulario: no hay ninguna palabra en ningún grupo.
        return [[] for _ in groups]
    words = vectorizer.get_feature_names_out()

    total = counts.sum(axis=0)
    prior = total / total.sum() * (PRIOR * total.sum())
    prior_sum = prior.sum()
    result = []
    for group in counts:
        rest = total - group
        n_group, n_rest = group.sum(), rest.sum()
        if n_group == 0:
            result.append([])
            continue
        delta = (
            np.log((group + prior) / (n_group + prior_sum - group - prior))
            - np.log((rest + prior) / (n_rest + prior_sum - rest - prior))
        )
        z = delta / np.sqrt(1 / (group + prior) + 1 / (rest + prior))
        top = np.argsort(z)[::-1][:top_n]
        result.append([(str(words[i]), float(z[i])) for i in top if z[i] > 0 and group[i] > 0])
    return result
