"""
Cobertura de la asignación: si los mensajes asignados a un tópico usan sus
palabras top más de lo que lo haría un mensaje cualquiera.

La cobertura de un mensaje es la fracción de sus tokens distintos que está
entre las top-N palabras de su tópico. Sola no dice mucho: un tópico con
palabras muy frecuentes ("gente", "años") cubre bien a cualquier mensaje. Por
eso se compara contra una línea base, la cobertura que tendría el tópico con
mensajes elegidos al azar:

    base(k) = promedio, sobre todos los mensajes, de su cobertura con k

Es el valor esperado exacto de mezclar las asignaciones al azar manteniendo el
tamaño de cada tópico, sin semilla ni repeticiones. El **lift** es
cobertura / base: 1 es lo mismo que asignar al azar, y cuanto más arriba,
más específicas del tópico son las palabras de sus mensajes.

Además cuenta los mensajes que estarían mejor cubiertos por otro tópico, que
son los candidatos a estar mal asignados (o a que el modelo los asignara por
algo que no se ve en las palabras top).

Textos y palabras se comparan en minúsculas (ver `tokenize`).

El grupo de mensajes sin tópico (el -1 de BERTopic) no es un tema. Queda con
sus números en `per_topic`, para poder mirarlo, pero no entra en el global ni
compite como "otro tópico": un mensaje no está mal asignado porque lo cubran
mejor las palabras de los que el modelo no pudo agrupar. Sus mensajes sí
cuentan en la línea base, que es sobre todos los mensajes del run.

Es una medida sobre las mismas palabras del modelo, no un juicio externo:
dice si la asignación es consistente con los tópicos, no si los tópicos
tienen sentido. Para eso, `coherence_npmi`.
"""

from collections import defaultdict

from ..input import EvaluationInput, tokenize
from . import method


def _ratio(num: float, den: float) -> float | None:
    return round(num / den, 4) if den > 0 else None


def _mean(values: list[float]) -> float:
    return sum(values) / len(values) if values else 0.0


@method("assignment_coverage", requires={"topics", "assignments", "texts"},
        params={"top_n": 10})
def assignment_coverage(data: EvaluationInput, params: dict) -> dict:
    top_n = params["top_n"]
    tops = {
        id_dt: set(topic.top_words(top_n))
        for id_dt, topic in data.topics.items() if topic.words
    }
    outliers = {id_dt for id_dt in tops if data.topics[id_dt].is_outlier}
    # Los tópicos de verdad: los que entran en el global y contra los que se
    # compara cada mensaje.
    real_ids = [id_dt for id_dt in tops if id_dt not in outliers]
    if not real_ids:
        raise ValueError(f"El run {data.id_r} no tiene palabras de tópicos para evaluar")

    # Sólo los mensajes que tienen asignación, texto y un tópico conocido. El
    # resto se cuenta para que se note si se pierden muchos.
    messages: list[tuple[int, set[str]]] = []
    without_text = without_topic = 0
    for id_m, id_dt in data.assignments.items():
        tokens = set(tokenize(data.texts.get(id_m)))
        if not tokens:
            without_text += 1
        elif id_dt not in tops:
            without_topic += 1
        else:
            messages.append((id_dt, tokens))
    if not messages:
        raise ValueError(f"El run {data.id_r} no tiene mensajes asignados con texto")

    topic_ids = list(tops)
    own: dict[int, list[float]] = defaultdict(list)
    base_sum: dict[int, float] = dict.fromkeys(topic_ids, 0.0)
    zero_by_topic: dict[int, int] = defaultdict(int)
    elsewhere_by_topic: dict[int, int] = defaultdict(int)

    # Una pasada por mensaje contra todos los tópicos: con decenas de miles de
    # mensajes y decenas de tópicos son intersecciones de sets chicos.
    for id_dt, tokens in messages:
        coverage = {k: len(tokens & tops[k]) / len(tokens) for k in topic_ids}
        mine = coverage[id_dt]
        own[id_dt].append(mine)
        for k in topic_ids:
            base_sum[k] += coverage[k]
        if mine == 0:
            zero_by_topic[id_dt] += 1
        # Estrictamente mayor: en un empate el modelo no se equivocó. Para un
        # mensaje sin tópico dice si algún tópico lo cubre mejor que las
        # palabras de su grupo.
        if max(coverage[k] for k in real_ids) > mine:
            elsewhere_by_topic[id_dt] += 1

    n = len(messages)
    base = {k: base_sum[k] / n for k in topic_ids}

    per_topic = {}
    for k in topic_ids:
        values = own.get(k, [])
        per_topic[k] = {
            "messages": len(values),
            "coverage": round(_mean(values), 4),
            "baseline": round(base[k], 4),
            "lift": _ratio(_mean(values), base[k]) if values else None,
            "zero_coverage": _ratio(zero_by_topic[k], len(values)),
            "better_elsewhere": _ratio(elsewhere_by_topic[k], len(values)),
        }

    # El global es sobre los mensajes de los tópicos de verdad. La base
    # pondera cada tópico por sus mensajes: es lo que daría la misma
    # asignación con los mensajes mezclados.
    n_real = sum(len(own.get(k, [])) for k in real_ids)
    if n_real == 0:
        raise ValueError(f"El run {data.id_r} no tiene mensajes con texto asignados a un tópico")
    coverage_global = _mean([c for k in real_ids for c in own.get(k, [])])
    baseline_global = sum(len(own.get(k, [])) * base[k] for k in real_ids) / n_real

    return {
        "global": {
            "value": _ratio(coverage_global, baseline_global),
            "coverage": round(coverage_global, 4),
            "baseline": round(baseline_global, 4),
            "zero_coverage": _ratio(sum(zero_by_topic[k] for k in real_ids), n_real),
            "better_elsewhere": _ratio(sum(elsewhere_by_topic[k] for k in real_ids), n_real),
            "messages": n_real,
        },
        "per_topic": per_topic,
        "detail": {
            "messages_without_text": without_text,
            "messages_without_topic": without_topic,
            "outliers": sorted(outliers),
            "messages_outlier": n - n_real,
        },
    }
