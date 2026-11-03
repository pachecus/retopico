"""
Diagnósticos: cuándo vincular por palabras no es confiable
==========================================================
El método por palabras sólo funciona si las palabras clave dicen algo. Dos casos
en los que no:

- **Tópicos de ruido**: casi todo su peso está en stopwords («de, que, la, los…»).
  Es lo que pasa con un pipeline que no las saca. Se marcan `sin_contenido`: no se
  vinculan (si no, un tópico basura que aparece todas las semanas sería la corriente más
  larga) pero se reportan.
- **Ventanas confusas**: los tópicos de la misma ventana se parecen tanto entre sí
  que, aunque tengan algo de contenido, no hay cómo decir cuál es cuál. Se avisa:
  cualquier vínculo que salga de ahí no es de fiar.
"""

from __future__ import annotations

from typing import Collection

import numpy as np

from .similitud import por_palabras
from .tipos import TopicoVentana, Ventana

# Con esta proporción de stopwords o más, un tópico no tiene contenido.
RUIDO_MAX = 0.70

# Una ventana es confusa si, entre sus propios temas, el parecido promedio o la
# proporción de pares que pasan el umbral superan esto. En una ventana sana de
# BERTopic ambos están cerca de cero.
CONFUSA_MEDIA = 0.15
CONFUSA_PROPORCION = 0.15


def proporcion_de_stopwords(topico: TopicoVentana, stopwords: Collection[str]) -> float:
    """El peso de sus palabras clave que está en `stopwords` (0 a 1)."""
    return float(sum(peso for palabra, peso in topico.palabras.items() if palabra in stopwords))


def marcar_sin_contenido(ventana: Ventana, stopwords: Collection[str], maximo: float = RUIDO_MAX) -> int:
    """Marca como `sin_contenido` los tópicos con `maximo` o más de stopwords.

    Cambia la ventana en el lugar. Devuelve cuántos marcó.
    """
    marcados = 0
    for topico in ventana.topicos:
        if topico.es_outlier or not topico.palabras:
            continue
        if proporcion_de_stopwords(topico, stopwords) >= maximo:
            topico.sin_contenido = True
            marcados += 1
    return marcados


def distinguibilidad(ventana: Ventana, umbral: float) -> dict[str, float | int | bool]:
    """Qué tan distintos son entre sí los temas de una ventana, por palabras.

    Returns:
        `temas`, `media` (parecido promedio entre pares de temas distintos),
        `proporcion` (de pares que pasan `umbral`) y `confusa`. Con menos de 3
        temas no hay de qué desconfiar: `confusa` es falso.
    """
    validos = ventana.indices_validos()
    if len(validos) < 3:
        return {"temas": len(validos), "media": 0.0, "proporcion": 0.0, "confusa": False}
    s = por_palabras(ventana, ventana)[np.ix_(validos, validos)]
    fuera = s[~np.eye(len(validos), dtype=bool)]
    media, proporcion = float(fuera.mean()), float((fuera >= umbral).mean())
    return {
        "temas": len(validos),
        "media": round(media, 3),
        "proporcion": round(proporcion, 3),
        "confusa": media >= CONFUSA_MEDIA or proporcion >= CONFUSA_PROPORCION,
    }


def advertencias(ventanas: list[Ventana], umbral: float, por_palabras_en_uso: bool = True) -> list[str]:
    """Los avisos de la serie, en texto para mostrar."""
    avisos = []
    for i, ventana in enumerate(ventanas):
        nombre = f"Ventana {i} (run {ventana.id_r}, {ventana.etiqueta})"
        sin_contenido = sum(1 for t in ventana.topicos if t.sin_contenido)
        if not ventana.indices_validos():
            avisos.append(f"{nombre}: ningún tópico tiene contenido"
                          + (f" ({sin_contenido} son casi puro stopword)" if sin_contenido else "") + ".")
            continue
        if por_palabras_en_uso:
            d = distinguibilidad(ventana, umbral)
            if d["confusa"]:
                avisos.append(
                    f"{nombre}: sus {d['temas']} temas se parecen demasiado entre sí por palabras "
                    f"(parecido medio {d['media']}, {d['proporcion']:.0%} de los pares pasan {umbral}): "
                    "los vínculos que salgan de acá no son de fiar. ¿El pipeline sacó las stopwords?"
                )
    return avisos
