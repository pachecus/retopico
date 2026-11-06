"""
Tipos de la evolución de tópicos
================================
Lo que la librería recibe y devuelve, en memoria y sin base de datos.

Una **ventana** es un run ya corrido sobre un período (por ejemplo una semana):
sus tópicos y los mensajes que cayeron en cada uno. Una **serie** es una lista de
ventanas en orden cronológico.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np


@dataclass
class TopicoVentana:
    """Un tópico de una ventana.

    Attributes:
        id_dt: Identificador del tópico en la base (`dynamic_topics.id_dt`).
        nombre: Cómo se muestra. Puede ser la lista de palabras o una etiqueta.
        palabras: `{palabra: peso}` en minúsculas, normalizado a suma 1 dentro del
            tópico: así un P(w|z) de BTM y un c-TF-IDF de BERTopic se pueden
            comparar. Vacío si el tópico no tiene palabras.
        mensajes: Ids de los mensajes asignados a este tópico. Vacío si no se
            cargaron: sin ellos no anda la medida por mensajes.
        es_outlier: Es el grupo de mensajes sin tópico (el -1 de BERTopic, o
            «Otros» del modelo LLM). No es un tema: no se vincula con nada, pero
            su tamaño se reporta porque su crecimiento es una señal.
        sin_contenido: Casi todo su peso está en stopwords (ver `diagnosticos`).
            Como el grupo «sin tópico», no se vincula pero se reporta.
        centroide: Promedio de los embeddings de sus mensajes, si se calculó.
    """

    id_dt: int
    nombre: str = ""
    palabras: dict[str, float] = field(default_factory=dict)
    mensajes: frozenset[int] = frozenset()
    es_outlier: bool = False
    sin_contenido: bool = False
    centroide: np.ndarray | None = None

    @property
    def n(self) -> int:
        """Cuántos mensajes tiene."""
        return len(self.mensajes)

    @property
    def excluido(self) -> bool:
        """No es un tema: no se vincula con nada."""
        return self.es_outlier or self.sin_contenido


@dataclass
class Ventana:
    """Un run sobre un período, con sus tópicos."""

    id_r: int
    etiqueta: str
    topicos: list[TopicoVentana] = field(default_factory=list)
    # De dónde salió el run: `desde` y `hasta` (ISO), `instancia`, `id_mi`,
    # `modelo`, `id_mdl` y `params_mi`. Lo llena `lectura`; sirve para avisar
    # cuando una serie mezcla configuraciones o ventanas que se pisan.
    meta: dict[str, Any] = field(default_factory=dict)

    @property
    def total(self) -> int:
        """Mensajes de la ventana, contando los que no cayeron en ningún tema."""
        return sum(t.n for t in self.topicos)

    @property
    def sin_topico(self) -> int:
        """Mensajes en el grupo «sin tópico»."""
        return sum(t.n for t in self.topicos if t.es_outlier)

    @property
    def sin_contenido(self) -> int:
        """Mensajes en tópicos que son casi puro stopword."""
        return sum(t.n for t in self.topicos if t.sin_contenido)

    def indices_validos(self) -> list[int]:
        """Posición de los tópicos que son temas: ni el grupo «sin tópico» ni los
        que no tienen contenido."""
        return [i for i, t in enumerate(self.topicos) if not t.excluido]
