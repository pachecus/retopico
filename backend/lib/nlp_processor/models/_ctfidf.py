"""c-TF-IDF: las palabras más distintivas de cada grupo de documentos.

La misma fórmula que BERTopic: los documentos de cada grupo se unen en uno, se
cuentan las palabras, se normaliza cada grupo por su largo (TF) y se multiplica
por ``log(1 + A / f)``, con ``A`` el promedio de palabras por grupo y ``f`` las
veces que aparece la palabra en todos los grupos. Una palabra pesa mucho en un
grupo si es frecuente ahí y rara en el resto.

Lo usa `LLMTopicModel` con ``palabras_clave="ctfidf"``: el LLM nombra y asigna,
y las palabras clave salen de los mensajes que quedaron en cada tópico.
"""

from __future__ import annotations

from typing import Sequence

import numpy as np

# Solo palabras de dos letras o más, sin dígitos ni guiones bajos: deja afuera
# los números y las etiquetas del preprocesamiento (`etq_num`, `etq_fecha`...).
PATRON_PALABRA = r"(?u)\b[^\W\d_]{2,}\b"


def ctfidf_keywords(
    groups: Sequence[Sequence[str]],
    top_n: int,
    stopwords: list[str] | None = None,
    min_df: int = 1,
) -> list[list[tuple[str, float]]]:
    """Las `top_n` palabras de cada grupo, con su peso c-TF-IDF, de mayor a menor.

    Args:
        groups: Los textos de cada grupo. Un grupo vacío da una lista vacía, pero
            cuenta igual para el IDF de los demás.
        top_n: Cuántas palabras por grupo.
        stopwords: Palabras que no pueden ser palabra clave.
        min_df: En cuántos grupos (no documentos) tiene que aparecer una palabra.

    Returns:
        Una lista por grupo, en el mismo orden. Las palabras con peso 0 no entran.
    """
    from sklearn.feature_extraction.text import CountVectorizer

    documents = [" ".join(texts) for texts in groups]
    if not any(d.strip() for d in documents):
        return [[] for _ in groups]
    vectorizer = CountVectorizer(
        token_pattern=PATRON_PALABRA, stop_words=stopwords or None, min_df=min_df,
    )
    try:
        counts = vectorizer.fit_transform(documents)
    except ValueError:
        # Sin vocabulario: todo eran stopwords, o nada llega a `min_df`.
        return [[] for _ in groups]

    counts = counts.astype(float).toarray()
    words = vectorizer.get_feature_names_out()
    totals = counts.sum(axis=1, keepdims=True)
    tf = np.divide(counts, totals, out=np.zeros_like(counts), where=totals > 0)
    average_words = counts.sum() / len(groups)
    idf = np.log(1 + average_words / counts.sum(axis=0))
    weights = tf * idf

    result = []
    for row in weights:
        top = np.argsort(row)[::-1][:top_n]
        result.append([(str(words[i]), float(row[i])) for i in top if row[i] > 0])
    return result
