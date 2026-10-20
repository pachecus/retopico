"""
Forma del resultado de un modelo de tópicos
===========================================
Propósito:
----------
`BaseTopicModel.transform()` devuelve `Any` a propósito: cada algoritmo entrega
lo que le es natural. Los que trabajan con distribuciones (BTM, LDA)
devuelven una matriz `(n_docs, n_topics)`; los que asignan un tópico por
documento (BERTopic, GSDMM) devuelven una etiqueta con algún score. El ETM
también trabaja con distribuciones, pero devuelve `Asignaciones` porque manda al
-1 los documentos sin palabras de su vocabulario.

Quien consume el resultado (el orquestador, el ejecutor del cluster) necesita
una sola forma para guardarlo. `normalizar_asignaciones` acepta las dos y
devuelve `Asignaciones`: un tópico por documento y el score de esa asignación.

Agregar un modelo nuevo no exige tocar nada de esto: alcanza con que su
`transform()` devuelva una matriz 2D o un `Asignaciones`.

Nota sobre el score:
--------------------
Su significado depende del modelo. En BTM, BDP y el ETM es la probabilidad P(z|d)
del tópico asignado; en GSDMM, la p(z|d) de su condicional, renormalizada sobre
los clusters con documentos; en BERTopic es la fuerza de pertenencia al grupo. Se guarda tal cual en
`message_dt.probability_mdt`, así que no se pueden comparar entre modelos.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Sequence

import numpy as np
from numpy.typing import NDArray


@dataclass(frozen=True)
class Asignaciones:
    """Un tópico por documento, con el score de esa asignación.

    Los tres arreglos tienen el mismo largo y el mismo orden que los textos con
    los que se llamó al modelo.

    Attributes:
        ids: Identificador de cada documento (`id_m`, o `id_t` si la unidad es el
            hilo).
        topic_idx: Índice del tópico asignado. Coincide con el `topic_id` que
            devuelve `get_topics()`. Puede ser -1 (el grupo sin tópico de
            BERTopic).
        scores: Score de la asignación. Ver la nota del módulo.
    """

    ids: NDArray[np.int64]
    topic_idx: NDArray[np.int64]
    scores: NDArray[np.float64]

    def __post_init__(self) -> None:
        # frozen=True impide asignar de la forma normal; así se normalizan los
        # tipos una sola vez, al construir.
        object.__setattr__(self, "ids", np.asarray(self.ids, dtype=np.int64))
        object.__setattr__(self, "topic_idx", np.asarray(self.topic_idx, dtype=np.int64))
        object.__setattr__(self, "scores", np.asarray(self.scores, dtype=np.float64))

        for nombre in ("ids", "topic_idx", "scores"):
            if getattr(self, nombre).ndim != 1:
                raise ValueError(f"'{nombre}' tiene que ser un arreglo de una dimensión.")
        if not (len(self.ids) == len(self.topic_idx) == len(self.scores)):
            raise ValueError(
                "ids, topic_idx y scores tienen que tener el mismo largo "
                f"({len(self.ids)}, {len(self.topic_idx)}, {len(self.scores)})."
            )

    def __len__(self) -> int:
        return len(self.ids)


def normalizar_asignaciones(crudo: Any, ids: Sequence[int]) -> Asignaciones:
    """Lleva lo que devolvió `transform()` a `Asignaciones`.

    Args:
        crudo: Un `Asignaciones` (se devuelve tal cual) o una matriz
            `(n_docs, n_topics)` de probabilidades, de la que se toma el tópico
            más probable de cada fila y su probabilidad.
        ids: Identificadores de los documentos, en el orden de los textos.

    Raises:
        ValueError: Si el largo de `ids` no coincide con el del resultado, o si
            la matriz no tiene tópicos.
        TypeError: Si `crudo` no es ninguna de las dos formas.
    """
    ids_lista = list(ids)

    if isinstance(crudo, Asignaciones):
        if list(crudo.ids) != ids_lista:
            raise ValueError(
                "Los ids del resultado no coinciden con los ids de los textos."
            )
        return crudo

    try:
        matriz = np.asarray(crudo, dtype=np.float64)
    except (TypeError, ValueError) as e:
        raise TypeError(
            f"transform() devolvió {type(crudo).__name__}, que no se puede "
            "interpretar. Tiene que ser una matriz (n_docs, n_topics) o un "
            "Asignaciones."
        ) from e

    if matriz.ndim != 2:
        raise TypeError(
            "transform() tiene que devolver una matriz de dos dimensiones "
            f"(n_docs, n_topics) o un Asignaciones; devolvió {matriz.ndim}D."
        )
    if matriz.shape[0] != len(ids_lista):
        raise ValueError(
            f"El resultado tiene {matriz.shape[0]} filas y se pasaron "
            f"{len(ids_lista)} ids."
        )
    if matriz.shape[1] == 0:
        raise ValueError("La matriz de resultado no tiene tópicos.")

    return Asignaciones(
        ids=ids_lista,
        topic_idx=matriz.argmax(axis=1),
        scores=matriz.max(axis=1),
    )
