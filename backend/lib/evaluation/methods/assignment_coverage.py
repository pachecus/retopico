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
tamaño de cada tópico, sin semilla ni repeticiones. La **concentración**
es cobertura / base: 1 es lo mismo que asignar al azar, y cuanto más arriba,
más específicas del tópico son las palabras de sus mensajes.

La concentración tiene un techo que depende del tamaño del tópico:

    lift_max(k) = n / mensajes de k

Es la concentración de un tópico cuyas palabras sólo aparecen en sus propios mensajes
(n son todos los mensajes de la base). Un tópico con el 0,1 % de los mensajes
puede llegar a 1000 y uno con la mitad, a 2, así que la concentración sin
ajustar infla a los chicos y no se compara entre tópicos de distinto tamaño.
Por eso se guarda también la **concentración ajustada**, qué parte del camino
entre el azar y el techo recorre el tópico:

    lift_normalized = (lift - 1) / (lift_max - 1)

En el resultado, y en estas fórmulas, se llaman `lift`, `lift_max` y
`lift_normalized`.

1 es que sus palabras sólo aparecen en sus mensajes, 0 lo mismo que el azar, y
negativo peor. El piso no es -1: con concentración 0 (otros mensajes usan sus
palabras y los suyos no) vale -m / (n - m), con m los mensajes del tópico. Uno
con el 90 % de los mensajes puede llegar a -9, y uno chico apenas baja de 0. En
la práctica es raro: un tópico grande rara vez deja de usar sus palabras.

No mide uso: un tópico puede dar alto aunque pocos de sus
mensajes usen sus palabras, si casi nadie más las usa. Se lee junto con
`zero_coverage`. El global es el de cada tópico pesado por sus
mensajes: el de un mensaje típico.

Un tópico cuyas palabras no aparecen en ningún mensaje tiene base 0: su
concentración es 0/0, que se toma como 1 (el azar), porque sus propios
mensajes tampoco las usan; así su ajustada da 0. Ese 1 no dice que sus
mensajes usen sus palabras: nadie las usa, y lo muestra su `zero_coverage` del 100 %. Lo mismo
un tópico real sin palabras (un LLM que sólo lo nombró): entra con cobertura 0
en vez de quedar afuera, así que sus mensajes cuentan en la base, en el techo
y en el global, y un tema que el modelo no supo describir baja el resultado en
lugar de no verse.

Además cuenta los mensajes que estarían mejor cubiertos por otro tópico, que
son los candidatos a estar mal asignados (o a que el modelo los asignara por
algo que no se ve en las palabras top).

Textos y palabras se comparan en minúsculas (ver `tokenize`), y en palabras
sueltas: una frase como "frente amplio" cuenta como "frente" y "amplio" (ver
`Topic.top_words`).

El grupo de mensajes sin tópico (el -1 de BERTopic) no es un tema. Queda con
sus números en `per_topic`, para poder mirarlo, pero no entra en el global ni
compite como "otro tópico": un mensaje no está mal asignado porque lo cubran
mejor las palabras de los que el modelo no pudo agrupar. Sus mensajes sí
cuentan en la línea base, que es sobre todos los mensajes del run, aunque el
grupo no tenga palabras (ETM, LDA y GSDMM lo guardan así).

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


def _round(value: float | None) -> float | None:
    return round(value, 4) if value is not None else None


def _normalized(lift: float | None, lift_max: float | None) -> float | None:
    """Qué parte del camino entre el azar (0) y el techo (1) recorre la concentración.

    None si el techo es 1: el tópico tiene todos los mensajes y no hay
    camino que recorrer.
    """
    if lift is None or lift_max is None or lift_max <= 1:
        return None
    # `+ 0.0` convierte el -0.0 que deja el redondeo de un valor apenas
    # negativo (concentración 0 con un techo enorme) en 0.0, que no se ve como "-0.000".
    return round((lift - 1) / (lift_max - 1), 4) + 0.0


@method("assignment_coverage", requires={"topics", "assignments", "texts"},
        params={"top_n": 10})
def assignment_coverage(data: EvaluationInput, params: dict) -> dict:
    top_n = params["top_n"]
    # El grupo sin tópico se reconoce por su marca, no por sus palabras: ETM,
    # LDA y GSDMM lo guardan sin ninguna.
    outliers = {id_dt for id_dt, topic in data.topics.items() if topic.is_outlier}
    # Todos los tópicos entran, tengan palabras o no, para que sus mensajes
    # cuenten en la base y en el techo. Uno real sin palabras (un LLM que sólo
    # lo nombró) es un tema que el modelo no describió: cuenta con cobertura 0,
    # como uno cuyas palabras no aparecen en ningún mensaje.
    tops = {id_dt: set(topic.top_words(top_n)) for id_dt, topic in data.topics.items()}
    # Los tópicos de verdad: los que entran en el global y contra los que se
    # compara cada mensaje.
    real_ids = [id_dt for id_dt in tops if id_dt not in outliers]
    if not any(tops[k] for k in real_ids):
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
        # Sin redondear, para que la ajustada no arrastre el redondeo.
        if not values:
            lift = None
        elif base[k] > 0:
            lift = _mean(values) / base[k]
        else:
            # Nadie usa sus palabras, ni sus propios mensajes (o no tiene):
            # 0/0, que es el azar. Así su ajustada da 0 y cuenta en el
            # global en vez de quedar afuera y mejorarlo.
            lift = 1.0
        # El techo: la concentración de un tópico cuyas palabras sólo aparecen
        # en sus mensajes. Es n / mensajes del tópico porque la base es sobre todos.
        lift_max = n / len(values) if values else None
        per_topic[k] = {
            "messages": len(values),
            "coverage": round(_mean(values), 4),
            "baseline": round(base[k], 4),
            "lift": _round(lift),
            "lift_max": _round(lift_max),
            "lift_normalized": _normalized(lift, lift_max),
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
    # La ajustada de un mensaje típico: la de cada tópico, pesada por sus
    # mensajes. Los tópicos sin ajustada no entran.
    normalized = [(per_topic[k]["messages"], per_topic[k]["lift_normalized"]) for k in real_ids
                  if per_topic[k]["lift_normalized"] is not None]
    normalized_weight = sum(m for m, _ in normalized)

    return {
        "global": {
            "value": _ratio(coverage_global, baseline_global),
            "lift_normalized": (
                round(sum(m * v for m, v in normalized) / normalized_weight, 4)
                if normalized_weight else None
            ),
            "coverage": round(coverage_global, 4),
            "baseline": round(baseline_global, 4),
            "zero_coverage": _ratio(sum(zero_by_topic[k] for k in real_ids), n_real),
            "better_elsewhere": _ratio(sum(elsewhere_by_topic[k] for k in real_ids), n_real),
            "messages": n_real,
            # En el global y no en `detail`: lo que no entra en los valores de
            # arriba es parte del resultado del run, y la comparación entre
            # runs (`GET /evaluations`) sólo ve el global.
            "messages_outlier": n - n_real,
        },
        "per_topic": per_topic,
        "detail": {
            "messages_without_text": without_text,
            "messages_without_topic": without_topic,
            "outliers": sorted(outliers),
        },
    }
