"""
Lo que recibe un método de evaluación.

`EvaluationInput` junta todo lo que un método podría necesitar de un run, pero
el orquestador sólo carga lo que el método declara en `requires`: la
diversidad no necesita los textos, y traerlos para nada sería leer decenas de
miles de filas en cada evaluación.

Esta librería no toca la base. Quien arma la entrada es el orquestador, con
`crud`; acá sólo se define la forma.
"""

import math
from dataclasses import dataclass, field
from typing import Any

# Lo que agrega `crud.guardar_topicos` cuando las palabras no entran en los 100
# caracteres de `name_dt`. La última palabra queda cortada y no sirve para
# medir nada.
TRUNCATION_MARK = "..."


def tokenize(text: str | None) -> list[str]:
    """Los tokens de un texto limpio, en minúsculas.

    Los textos ya vienen limpios con el pipeline del run, así que partir por
    espacios da los mismos tokens que vio el modelo. Las minúsculas son para
    que coincidan con las palabras de los tópicos: el pipeline de embeddings
    conserva las mayúsculas ("Uruguay") y BERTopic guarda sus palabras clave
    en minúsculas ("uruguay"). Sin esto, "uruguay" se contaba en 6 mensajes
    del run 47 cuando aparece en 72.
    """
    return (text or "").lower().split()


def parse_topic_name(name_dt: str | None) -> list[str]:
    """Las palabras de un tópico a partir de su `name_dt`.

    Sólo para los tópicos guardados antes de que existiera `keywords_dt`, que
    tienen las palabras concatenadas en el nombre, separadas por ", ".

    Descarta la última palabra si vino cortada por el límite de 100
    caracteres: una palabra a medias sumaría como "única" en la diversidad sin
    serlo.
    """
    if not name_dt:
        return []
    words = [w.strip() for w in name_dt.split(", ")]
    if words and words[-1].endswith(TRUNCATION_MARK):
        words = words[:-1]
    return [w for w in words if w]


@dataclass(frozen=True)
class Topic:
    """Un tópico de un run, tal como lo recibe un método.

    - `name`: su `name_dt`. Puede ser la lista de palabras o un nombre legible
      ("Sin tópico", la etiqueta de un LLM): no es de donde salen las palabras.
    - `words`: sus palabras, de mayor a menor peso, tal como las dio el
      modelo: pueden ser frases ("frente amplio"). Los métodos las leen con
      `top_words` y `top_weights`, que las separan.
    - `weights`: el peso de cada palabra, en paralelo a `words`. Es el que dio
      el modelo (P(w|z) en BTM, c-TF-IDF en BERTopic): no siempre es una
      probabilidad ni suma 1, y sólo están los de las palabras guardadas, no
      la distribución entera. Quien los use tiene que normalizar dentro del
      tópico. Vacío si el tópico no tiene pesos.
    - `is_outlier`: es el grupo de mensajes sin tópico (el -1 de BERTopic).
      Qué hacer con él lo decide cada método.
    """
    name: str | None = None
    words: list[str] = field(default_factory=list)
    weights: list[float] = field(default_factory=list)
    is_outlier: bool = False

    def top_words(self, top_n: int) -> list[str]:
        """Las top-N palabras sueltas, en minúsculas y sin repetir, en el
        mismo orden.

        En minúsculas para compararlas con los textos de `tokenize`. Las
        frases se separan por espacios ("frente amplio" → "frente",
        "amplio"), igual que los textos: el LLM escribe palabras clave de
        varias palabras y los demás modelos sólo dan palabras sueltas, así que
        sin separarlas no coincidirían nunca con un token y el LLM se mediría
        en otra unidad. N cuenta las palabras ya separadas.

        Una palabra puede repetirse ("Uruguay" y "uruguay" en BTM, porque
        `lemmatize` deja algunos nombres propios con mayúscula, o "partido" en
        dos frases): queda una sola vez y entra la siguiente.
        """
        parts = (part for word in self.words for part in word.lower().split())
        return list(dict.fromkeys(parts))[:top_n]

    def top_weights(self, top_n: int) -> dict[str, float]:
        """`{palabra: peso}` de las top-N, con las palabras como en
        `top_words`. Vacío si el tópico no tiene pesos.

        Cada parte de una frase lleva el peso de la frase. Si una palabra
        viene repetida queda su primer peso, que es el mayor.
        """
        top: dict[str, float] = {}
        for word, weight in zip(self.words, self.weights):
            for part in word.lower().split():
                top.setdefault(part, weight)
        return dict(list(top.items())[:top_n])


def _weight(pair) -> float | None:
    """El peso de un par `[palabra, peso]`, o None si no trae uno que sirva."""
    if len(pair) < 2 or isinstance(pair[1], bool) or not isinstance(pair[1], (int, float)):
        return None
    return float(pair[1]) if math.isfinite(pair[1]) else None


def build_topic(name_dt: str | None, keywords_dt: list | None,
                is_outlier_dt: bool = False) -> Topic:
    """El `Topic` de una fila de `dynamic_topics`.

    Las palabras y sus pesos salen de `keywords_dt` (`[[palabra, peso], ...]`,
    de mayor a menor), que las guarda completas y no depende de que `name_dt`
    sea la lista de palabras. Los tópicos guardados antes de que existiera la
    columna la tienen en NULL: sus palabras siguen saliendo de `name_dt` y
    quedan sin pesos.

    Una lista vacía no es NULL: es un tópico al que el modelo no le dio
    palabras (un LLM que sólo lo nombró, "Gastronomía"), y queda sin palabras.
    Sacarlas del nombre lo mediría por su etiqueta: "Fultura y Espectáculos"
    entraba a la coherencia como "y" y "espectáculos".

    Los pesos van todos o ninguno: si a alguna palabra le falta el suyo, el
    tópico queda sin pesos en vez de con una lista que no se corresponde con
    `words`.
    """
    is_outlier = bool(is_outlier_dt)
    if keywords_dt is None:
        return Topic(name=name_dt, words=parse_topic_name(name_dt), is_outlier=is_outlier)

    pairs = [pair for pair in keywords_dt if pair and str(pair[0]).strip()]
    weights = [_weight(pair) for pair in pairs]
    return Topic(
        name=name_dt,
        words=[str(pair[0]) for pair in pairs],
        weights=[] if None in weights else weights,
        is_outlier=is_outlier,
    )


@dataclass
class EvaluationInput:
    """Datos de un run para evaluar. Los campos que el método no pidió quedan
    vacíos.

    - `topics`: {id_dt: Topic}, con el nombre, las palabras y sus pesos.
    - `assignments`: {id_m: id_dt}, el tópico dominante de cada mensaje.
    - `texts`: {id_m: texto limpio}, con el pipeline del run.
    - `source_counts`: filas {id_sm, source, id_f, forum, id_dt, messages}:
      cuántos mensajes de cada foro cayeron en cada tópico.
    - `embeddings`: {id_m: vector}. Hoy no hay ninguno calculado.
    """
    id_r: int
    topics: dict[int, Topic] = field(default_factory=dict)
    assignments: dict[int, int] = field(default_factory=dict)
    texts: dict[int, str] = field(default_factory=dict)
    source_counts: list[dict[str, Any]] = field(default_factory=list)
    embeddings: dict[int, list[float]] = field(default_factory=dict)


# Lo que un método puede pedir en `requires`. Se valida al registrarlo para que
# un typo falle en el import y no a mitad de una evaluación.
INPUT_FIELDS = frozenset({"topics", "assignments", "texts", "source_counts", "embeddings"})
