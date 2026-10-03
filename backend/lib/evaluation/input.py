"""
Lo que recibe un método de evaluación.

`EvaluationInput` junta todo lo que un método podría necesitar de un run, pero
el orquestador sólo carga lo que el método declara en `requires`: la
diversidad no necesita los textos, y traerlos para nada sería leer decenas de
miles de filas en cada evaluación.

Esta librería no toca la base. Quien arma la entrada es el orquestador, con
`crud`; acá sólo se define la forma.
"""

from dataclasses import dataclass, field
from typing import Any

# Lo que agrega `crud.guardar_topicos` cuando las palabras no entran en los 100
# caracteres de `name_dt`. La última palabra queda cortada y no sirve para
# medir nada.
TRUNCATION_MARK = "..."


def parse_topic_name(name_dt: str | None) -> list[str]:
    """Las palabras de un tópico a partir de su `name_dt`.

    Hoy las palabras viven concatenadas en el nombre, separadas por ", ",
    porque todavía no tienen campo propio. Cuando lo tengan, esta es la única
    función que hay que cambiar.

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


def topic_words(keywords_dt: list | None, name_dt: str | None) -> list[str]:
    """Las palabras de un tópico: de `keywords_dt` si las tiene, si no de `name_dt`.

    `keywords_dt` guarda las palabras completas con su peso (`[[palabra, peso],
    ...]`, de mayor a menor), sin el corte a 100 caracteres, y no depende de que
    `name_dt` sea la lista de palabras: puede ser un nombre legible (el tópico sin
    tópico de BERTopic se llama "Sin tópico"). Los tópicos guardados antes de que
    existiera la columna la tienen en NULL y siguen saliendo de `name_dt`.
    """
    if keywords_dt:
        return [str(par[0]) for par in keywords_dt if par and str(par[0]).strip()]
    return parse_topic_name(name_dt)


@dataclass
class EvaluationInput:
    """Datos de un run para evaluar. Los campos que el método no pidió quedan
    vacíos.

    - `topics`: {id_dt: [palabras]}, en el orden del modelo (de más a menos
      probable).
    - `assignments`: {id_m: id_dt}, el tópico dominante de cada mensaje.
    - `texts`: {id_m: texto limpio}, con el pipeline del run.
    - `source_counts`: filas {id_sm, source, id_f, forum, id_dt, messages}:
      cuántos mensajes de cada foro cayeron en cada tópico.
    - `embeddings`: {id_m: vector}. Hoy no hay ninguno calculado.
    """
    id_r: int
    topics: dict[int, list[str]] = field(default_factory=dict)
    assignments: dict[int, int] = field(default_factory=dict)
    texts: dict[int, str] = field(default_factory=dict)
    source_counts: list[dict[str, Any]] = field(default_factory=list)
    embeddings: dict[int, list[float]] = field(default_factory=dict)


# Lo que un método puede pedir en `requires`. Se valida al registrarlo para que
# un typo falle en el import y no a mitad de una evaluación.
INPUT_FIELDS = frozenset({"topics", "assignments", "texts", "source_counts", "embeddings"})
