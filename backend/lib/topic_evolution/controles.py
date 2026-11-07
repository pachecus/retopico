"""
Controles de cordura
====================
Antes de creerle al método de vínculos hay que ver que anda donde se conoce la
respuesta.

**Misma ventana, dos runs.** Dos runs sobre el mismo período tienen los mismos
mensajes, así que los mensajes dicen exactamente qué tópico de uno es cuál del
otro. Esa respuesta sirve para medir a la medida por palabras, que es la única
que anda entre períodos distintos: si no logra reencontrar lo que los mensajes ya
saben, tampoco va a servir entre semanas.
"""

from __future__ import annotations

from typing import Any

import numpy as np

from .similitud import matriz_score, mensajes_compartidos, por_mensajes
from .tipos import Ventana


def acuerdo_con_mensajes(
    a: Ventana, b: Ventana, medida: str = "palabras", min_referencia: float = 0.5,
) -> dict[str, Any]:
    """Qué tanto la `medida` encuentra, para cada tópico de `a`, el mismo par en
    `b` que encuentran los mensajes.

    Sólo se evalúan los tópicos con un par claro por mensajes (`min_referencia`
    o más): si un tópico se reparte entre varios, no hay una respuesta única.

    Returns:
        `evaluados` (cuántos tópicos tenían un par claro), `aciertos_1` (la medida
        pone a ese par primero) y `aciertos_3` (entre sus tres primeros), con sus
        tasas, más `mensajes_compartidos` y el largo medio del par claro.
    """
    compartidos = mensajes_compartidos(a, b)
    if compartidos == 0:
        raise ValueError("Las ventanas no comparten mensajes: no hay respuesta contra la cual medir.")

    referencia = por_mensajes(a, b)
    prueba, _ = matriz_score(a, b, medida)
    evaluados = aciertos_1 = aciertos_3 = 0
    for i in a.indices_validos():
        if referencia[i].max() < min_referencia:
            continue
        esperado = int(referencia[i].argmax())
        mejores = [int(j) for j in np.argsort(-prueba[i])[:3]]
        evaluados += 1
        aciertos_1 += mejores[0] == esperado
        aciertos_3 += esperado in mejores
    return {
        "medida": medida,
        "mensajes_compartidos": compartidos,
        "topicos_de_a": len(a.indices_validos()),
        "topicos_de_b": len(b.indices_validos()),
        "evaluados": evaluados,
        "aciertos_1": aciertos_1,
        "aciertos_3": aciertos_3,
        "tasa_1": round(aciertos_1 / evaluados, 3) if evaluados else None,
        "tasa_3": round(aciertos_3 / evaluados, 3) if evaluados else None,
    }
