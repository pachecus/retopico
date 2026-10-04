"""
Flujo de fuentes a tópicos: cuántos mensajes de cada red y de cada foro
cayeron en cada tópico. Es el insumo del Sankey de la página de Tópicos.

Además del conteo, calcula la entropía normalizada de cada tópico entre redes:
0 si todos sus mensajes vienen de una sola red, 1 si se reparten parejo entre
todas las redes del run. Separa los tópicos transversales de los que son
propios de una comunidad, que es lo que el gráfico sugiere pero no mide.

El conteo pesado (agrupar mensajes por hilo y tópico) ya viene hecho en
`source_counts` desde `crud.topic_counts_by_source`; acá sólo se reordena.
"""

import math
from collections import Counter

from ..input import EvaluationInput
from . import method


def _normalized_entropy(counts: list[int], n_sources: int) -> float | None:
    """Entropía de la distribución sobre `n_sources` redes, entre 0 y 1.

    None si el run tiene una sola red: no hay reparto posible que medir.
    """
    if n_sources < 2:
        return None
    total = sum(counts)
    if total == 0:
        return None
    h = -sum((c / total) * math.log(c / total) for c in counts if c > 0)
    return round(h / math.log(n_sources), 4)


@method("source_flow", requires={"topics", "source_counts"})
def source_flow(data: EvaluationInput, params: dict) -> dict:
    if not data.source_counts:
        raise ValueError(f"El run {data.id_r} no tiene mensajes asignados a tópicos")

    sources: dict[str, str] = {}
    forums: dict[str, dict] = {}
    per_source_total: Counter = Counter()
    by_topic: dict[int, dict[str, Counter]] = {
        id_dt: {"sources": Counter(), "forums": Counter()} for id_dt in data.topics
    }

    for row in data.source_counts:
        # Claves string desde el principio: van a terminar en JSON igual.
        id_sm, id_f, id_dt = str(row["id_sm"]), str(row["id_f"]), row["id_dt"]
        n = int(row["messages"])
        sources[id_sm] = row["source"]
        forums[id_f] = {"name": row["forum"], "id_sm": id_sm}
        per_source_total[id_sm] += n
        # Un tópico con mensajes pero sin fila en `topics` no debería existir;
        # si pasa, se cuenta igual en vez de perder los mensajes.
        topic = by_topic.setdefault(id_dt, {"sources": Counter(), "forums": Counter()})
        topic["sources"][id_sm] += n
        topic["forums"][id_f] += n

    per_topic = {}
    for id_dt, topic in by_topic.items():
        per_topic[id_dt] = {
            "words": data.topics[id_dt].words if id_dt in data.topics else [],
            "messages": sum(topic["sources"].values()),
            "per_source": dict(topic["sources"]),
            "per_forum": dict(topic["forums"]),
            "source_entropy": _normalized_entropy(list(topic["sources"].values()), len(sources)),
        }

    return {
        "global": {
            "messages": sum(per_source_total.values()),
            "per_source": dict(per_source_total),
            "topics_without_messages": sorted(
                id_dt for id_dt, t in per_topic.items() if t["messages"] == 0
            ),
        },
        "per_topic": per_topic,
        "detail": {"sources": sources, "forums": forums},
    }
