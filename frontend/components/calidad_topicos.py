"""
Componente: la calidad de cada tópico de un run, juntando sus evaluaciones.

Cada método de `lib/evaluation` guarda su resultado por tópico en
`per_topic`, pero cada uno por separado. Acá se cruzan por `id_dt` en una
fila por tópico, se marcan las alertas y se resume el run. Funciones puras,
sin Streamlit ni API, igual que `sankey.py`: la página les pasa los
`results_ev` y dibuja lo que devuelven.

Ningún número tiene un umbral absoluto de "bueno" (ver el README de
`lib/evaluation`). Las alertas usan umbrales fijos que salieron de mirar los
runs de BTM 31 a 34: sirven para saber qué tópicos mirar primero, no para
descartarlos solos.
"""

import statistics

from .estados import FINISHED
from .sankey import TOPIC_COLOR, topic_numbers

# ── Umbrales de las alertas ───────────────────────────────────────────────────
# Concentración: 1 es lo que daría asignar los mensajes al azar.
LIFT_RANDOM = 1.0
# Cajón de sastre: la mitad de sus mensajes encajan mejor en otro tópico y sus
# palabras casi no son propias.
CATCHALL_ELSEWHERE = 0.5
CATCHALL_EXCLUSIVE = 3
# Plantilla o bot: casi todos sus mensajes usan sus palabras top. En redes eso
# no pasa con un tema de conversación, sí con mensajes armados.
TEMPLATE_ZERO_COVERAGE = 0.10
# Pocas palabras evaluadas: pasa con los LLM, que escriben pocas palabras
# clave, con las que no están en los mensajes y cuando `name_dt` corta en 100
# caracteres (los tokens de emojis son largos). Con dos palabras la NPMI mide
# un solo par.
MIN_WORDS = 5
# Marginal: con muy pocos mensajes cualquier métrica es ruido.
MARGINAL_SHARE = 0.5
# NPMI: 0 es lo que daría el azar.
NPMI_RANDOM = 0.0
# Parecido a otro: coseno con su tópico más cercano. En los runs 35 a 39 el par
# más parecido de cada run da entre 0,52 y 0,55, y el resto queda por debajo.
SIMILARITY_OVERLAP = 0.5

# Clave → (etiqueta, explicación). El orden es el de la tabla.
ALERTS = {
    # Se calcula con la concentración sin ajustar (< 1), que es lo mismo que la
    # ajustada < 0, y además alcanza al tópico que tiene todos los mensajes y no
    # tiene ajustada.
    "random": ("Peor que el azar",
               "concentración ajustada < 0: sus mensajes usan sus palabras menos que un mensaje cualquiera."),
    "catchall": ("Cajón de sastre",
                 f"≥ {CATCHALL_ELSEWHERE:.0%} de sus mensajes encajan mejor en otro tópico y tiene "
                 f"≤ {CATCHALL_EXCLUSIVE} palabras propias."),
    "incoherent": ("Incoherente",
                   f"NPMI < {NPMI_RANDOM:g}: sus palabras aparecen juntas menos que por azar."),
    "similar": ("Parecido a otro",
                f"coseno ≥ {SIMILARITY_OVERLAP:g} con su tópico más parecido: comparten las palabras "
                "que más pesan. Candidatos a fusionar."),
    "template": ("Plantilla o bot",
                 f"< {TEMPLATE_ZERO_COVERAGE:.0%} de sus mensajes no usa ninguna de sus palabras: "
                 "suelen ser mensajes armados, no un tema."),
    "few_words": ("Pocas palabras",
                  f"< {MIN_WORDS} palabras evaluadas: sus métricas miden poco. Pasa con las pocas "
                  "palabras clave que escribe un LLM, con las que no aparecen en los mensajes y "
                  "con los nombres cortados en 100 caracteres."),
    "marginal": ("Marginal",
                 f"< {MARGINAL_SHARE:g} % de los mensajes del run: sus métricas son ruidosas."),
}

# Métricas por tópico que se pueden usar para colorear u ordenar.
# Clave de la fila → (etiqueta, mejor si es "high" | "low" | None).
METRICS = {
    "npmi": ("Coherencia NPMI", "high"),
    "npmi_weighted": ("Coherencia NPMI ponderada", "high"),
    "cv": ("Coherencia C_V", "high"),
    "lift_normalized": ("Concentración ajustada", "high"),
    "lift": ("Concentración", "high"),
    "better_elsewhere": ("Mejor en otro tópico", "low"),
    "exclusive_words": ("Palabras propias", "high"),
    "similarity": ("Similitud con el más parecido", "low"),
    "source_entropy": ("Reparto entre redes", None),
}

# Cómo leer el valor global de cada método, para el panel de evaluaciones.
METHOD_HINTS = {
    "topic_diversity": "de 1/K a 1 · más es mejor",
    "coherence_npmi": "de -1 a 1 · 0 = azar · más es mejor",
    "coherence_cv": "de 0 a 1 · más es mejor",
    # La concentración sin ajustar: sólo se muestra si el resultado no trae la
    # ajustada.
    "assignment_coverage": "concentración · 1 = azar · más es mejor",
    "topic_similarity": "de 0 a 1 · promedio de todos los pares · menos es mejor",
    "coherence_npmi_weighted": "de -1 a 1 · 0 = azar · más es mejor",
    # No es un método: el campo `lift_normalized` de `assignment_coverage`.
    "lift_normalized": "hasta 1 (techo) · 0 = azar · negativo es peor, y en un tópico grande "
                       "puede bajar de -1 · más es mejor · leelo junto con el uso · "
                       "no cuenta a los outliers",
}

# Escalas de color: de peor a mejor, o una secuencial si la métrica no tiene
# un lado bueno. Mismos tonos que la paleta del Sankey.
_SCALE_GOOD = ["#D9776A", TOPIC_COLOR, "#8DB580"]
_SCALE_NEUTRAL = ["#E0A458", TOPIC_COLOR, "#7FB5E0"]


def finished_results(evaluations: list[dict]) -> dict[str, dict]:
    """`{name_em: results_ev}` de las evaluaciones terminadas y sin error."""
    return {
        ev["name_em"]: ev["results_ev"]
        for ev in evaluations
        if ev.get("status_ev") == FINISHED
        and ev.get("results_ev")
        and "error" not in ev["results_ev"]
    }


def _per_topic(results: dict[str, dict], method: str) -> dict:
    return (results.get(method) or {}).get("per_topic") or {}


def topic_alerts(row: dict) -> list[str]:
    """Las claves de `ALERTS` que aplican a una fila. Una métrica que falta
    (método sin calcular) no dispara nada, y el grupo sin tópico tampoco: no
    es un tema, así que no hay nada que revisar en él."""
    def below(key, threshold):
        return row.get(key) is not None and row[key] < threshold

    if row.get("is_outlier"):
        return []
    alerts = []
    if below("lift", LIFT_RANDOM):
        alerts.append("random")
    if (row.get("better_elsewhere") is not None and row["better_elsewhere"] >= CATCHALL_ELSEWHERE
            and row.get("exclusive_words") is not None and row["exclusive_words"] <= CATCHALL_EXCLUSIVE):
        alerts.append("catchall")
    if below("npmi", NPMI_RANDOM):
        alerts.append("incoherent")
    if row.get("similarity") is not None and row["similarity"] >= SIMILARITY_OVERLAP:
        alerts.append("similar")
    if below("zero_coverage", TEMPLATE_ZERO_COVERAGE):
        alerts.append("template")
    if below("words_evaluated", MIN_WORDS):
        alerts.append("few_words")
    if below("share", MARGINAL_SHARE):
        alerts.append("marginal")
    return alerts


def _ficha_topics(topics: list[dict] | None) -> dict[str, dict]:
    """`{id_dt: {"words", "is_outlier"}}` a partir de los `topics` de la ficha
    del run, con el `id_dt` como texto, igual que las claves de `per_topic`."""
    by_id = {}
    for topic in topics or []:
        keywords = topic.get("keywords_dt")
        if keywords:
            words = [str(pair[0]) for pair in keywords if pair]
        else:
            # Los guardados antes de `keywords_dt` tienen las palabras en el nombre.
            words = [w for w in (topic.get("name_dt") or "").split(", ") if w]
        by_id[str(topic["id_dt"])] = {"words": words,
                                      "is_outlier": bool(topic.get("is_outlier_dt"))}
    return by_id


def _outlier_ids(results: dict[str, dict]) -> set[str]:
    """Los `id_dt` que algún método marcó como el grupo sin tópico. Es el
    respaldo de la ficha: cada método los lista en su `detail`."""
    ids = set()
    for result in results.values():
        detail = result.get("detail") or {}
        skipped = detail.get("skipped")
        listed = (detail.get("outliers") or []) + (
            skipped.get("outliers") or [] if isinstance(skipped, dict) else [])
        ids.update(str(i) for i in listed)
    return ids


def topic_rows(results: dict[str, dict], topics: list[dict] | None = None) -> list[dict]:
    """Una fila por tópico con lo que dice cada método sobre él.

    Las columnas de un método sin calcular quedan en None. El número de
    tópico (`T3`) es el mismo que usa el Sankey.

    `topics` son los tópicos de la ficha del run. De ahí salen las palabras
    cuando ningún método calculado las guarda (`assignment_coverage`,
    `topic_diversity` y `topic_similarity` no lo hacen) y la marca del grupo
    sin tópico (`is_outlier`).
    """
    flow = _per_topic(results, "source_flow")
    npmi = _per_topic(results, "coherence_npmi")
    cv = _per_topic(results, "coherence_cv")
    coverage = _per_topic(results, "assignment_coverage")
    diversity = _per_topic(results, "topic_diversity")
    similarity = _per_topic(results, "topic_similarity")
    weighted = _per_topic(results, "coherence_npmi_weighted")

    ids = (set(flow) | set(npmi) | set(cv) | set(coverage) | set(diversity)
           | set(similarity) | set(weighted))
    if not ids:
        return []
    from_ficha = _ficha_topics(topics)
    # Numerados sobre todos los tópicos del run (los de la ficha) y no solo
    # sobre los que trae alguna evaluación: así el T12 de acá es el T12 de «En
    # el tiempo», que numera todos los tópicos, aunque un método saltee alguno.
    numbers = topic_numbers(dict.fromkeys(ids | set(from_ficha)))
    outliers = _outlier_ids(results)

    def messages_of(id_dt):
        # source_flow cuenta todos los mensajes asignados; assignment_coverage
        # sólo los que tienen texto, así que es el respaldo.
        if id_dt in flow:
            return flow[id_dt].get("messages")
        return (coverage.get(id_dt) or {}).get("messages")

    total = sum(messages_of(i) or 0 for i in ids)

    rows = []
    for id_dt in sorted(ids, key=int):
        f, n, c, a, d = (flow.get(id_dt, {}), npmi.get(id_dt, {}), cv.get(id_dt, {}),
                         coverage.get(id_dt, {}), diversity.get(id_dt, {}))
        s, w = similarity.get(id_dt, {}), weighted.get(id_dt, {})
        t = from_ficha.get(id_dt, {})
        words = (f.get("words") or n.get("words") or c.get("words") or w.get("words")
                 or t.get("words") or [])
        # `nearest` viene como número y las claves de `per_topic` como texto.
        nearest = str(s["nearest"]) if s.get("nearest") is not None else None
        # Las palabras que de verdad entraron en la medida: las de alguna
        # coherencia (dentro del vocabulario) o, si no se calculó ninguna, las
        # top-N.
        measured = next((m["words"] for m in (n, c, w) if "words" in m), None)
        if measured is not None:
            words_evaluated = len(measured)
        elif d:
            words_evaluated = d["exclusive_words"] + len(d["shared_words"])
        else:
            words_evaluated = None
        messages = messages_of(id_dt)
        row = {
            "id_dt": id_dt,
            "number": numbers[id_dt],
            "words": words,
            "is_outlier": bool(t.get("is_outlier")) or id_dt in outliers,
            "messages": messages,
            "share": round(100 * messages / total, 2) if messages is not None and total else None,
            "npmi": n.get("value"),
            "npmi_weighted": w.get("value"),
            "cv": c.get("value"),
            "lift": a.get("lift"),
            # El techo de la concentración (crece cuanto más chico es el tópico)
            # y qué parte del camino entre el azar y ese techo recorre.
            "lift_max": a.get("lift_max"),
            "lift_normalized": a.get("lift_normalized"),
            "coverage": a.get("coverage"),
            "zero_coverage": a.get("zero_coverage"),
            "better_elsewhere": a.get("better_elsewhere"),
            "exclusive_words": d.get("exclusive_words"),
            "words_evaluated": words_evaluated,
            "source_entropy": f.get("source_entropy"),
            # Con el tópico que más se le parece: el coseno, cuál es y qué
            # palabras comparten.
            "similarity": s.get("value"),
            "nearest": nearest,
            "nearest_number": numbers.get(nearest),
            "nearest_shared": s.get("shared_words") or [],
        }
        row["alerts"] = topic_alerts(row)
        rows.append(row)
    return rows


def similar_pairs(results: dict[str, dict], rows: list[dict]) -> list[dict]:
    """Los pares de tópicos más parecidos del run, del más al menos parecido,
    con las filas de `topic_rows` de cada uno.

    Salen de `detail.most_similar` de `topic_similarity`, que guarda sólo los
    primeros y no la matriz entera. Sin esa evaluación, lista vacía.
    """
    by_id = {r["id_dt"]: r for r in rows}
    detail = (results.get("topic_similarity") or {}).get("detail") or {}
    pairs = []
    for pair in detail.get("most_similar") or []:
        a, b = by_id.get(str(pair["a"])), by_id.get(str(pair["b"]))
        if a is None or b is None:
            continue
        pairs.append({"a": a, "b": b, "value": pair["value"],
                      "shared_words": pair.get("shared_words") or []})
    return pairs


def metric_summary(rows: list[dict], key: str) -> dict | None:
    """Media, mediana y media ponderada por mensajes de una métrica.

    La media que guarda la evaluación pesa igual un tópico de 40 mensajes que
    uno de 10.000, y unos pocos extremos (los de emojis) la mueven: la
    mediana y la ponderada lo dejan a la vista.
    """
    pairs = [(r[key], r["messages"] or 0) for r in rows if r.get(key) is not None]
    if not pairs:
        return None
    values = [v for v, _ in pairs]
    weight = sum(m for _, m in pairs)
    return {
        "mean": round(statistics.fmean(values), 4),
        "median": round(statistics.median(values), 4),
        "weighted": round(sum(v * m for v, m in pairs) / weight, 4) if weight else None,
        "topics": len(values),
    }


def _hex_to_rgb(hex_color: str) -> tuple[int, int, int]:
    h = hex_color.lstrip("#")
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


def _interpolate(scale: list[str], t: float) -> str:
    """Color en la posición `t` (0 a 1) de una escala de colores parejos."""
    t = min(max(t, 0.0), 1.0) * (len(scale) - 1)
    i = min(int(t), len(scale) - 2)
    a, b = _hex_to_rgb(scale[i]), _hex_to_rgb(scale[i + 1])
    frac = t - i
    return "#" + "".join(f"{round(x + (y - x) * frac):02x}" for x, y in zip(a, b))


def metric_colors(rows: list[dict], key: str) -> dict[str, str]:
    """`{id_dt: color}` según la posición del tópico en el ranking de la
    métrica, no según su valor: los tópicos de emojis tienen una concentración de 40
    contra 2 o 3 del resto, y con una escala lineal todo lo demás quedaría
    del mismo color. Los que no tienen valor quedan en el gris de siempre.
    """
    _, better = METRICS[key]
    scale = _SCALE_NEUTRAL if better is None else _SCALE_GOOD
    ranked = sorted((r for r in rows if r.get(key) is not None), key=lambda r: r[key])
    if better == "low":
        ranked.reverse()
    colors = {r["id_dt"]: TOPIC_COLOR for r in rows}
    last = max(len(ranked) - 1, 1)
    for pos, r in enumerate(ranked):
        colors[r["id_dt"]] = _interpolate(scale, pos / last)
    return colors


def metric_legend(rows: list[dict], key: str) -> dict | None:
    """Lo que hace falta para dibujar la leyenda de `metric_colors`: la escala
    y qué valor de la métrica quedó en cada punta. None si ningún tópico
    tiene valor.

    Las puntas son los valores del primero y del último del ranking: el color
    sale del puesto, así que entre medio no hay una escala lineal que marcar.
    """
    label, better = METRICS[key]
    values = sorted(r[key] for r in rows if r.get(key) is not None)
    if not values:
        return None
    if better == "low":
        values.reverse()
    return {
        "label": label,
        "colors": _SCALE_NEUTRAL if better is None else _SCALE_GOOD,
        "ends": ("más bajo", "más alto") if better is None else ("peor", "mejor"),
        "values": (values[0], values[-1]),
        "missing": sum(1 for r in rows if r.get(key) is None),
        "missing_color": TOPIC_COLOR,
    }


def _fmt(value, digits: int = 2) -> str:
    return "—" if value is None else f"{value:.{digits}f}"


def topic_hover(row: dict) -> str:
    """Las métricas de un tópico en una línea, para el hover del Sankey."""
    parts = [f"NPMI {_fmt(row['npmi'], 3)}",
             f"concentración ajustada {_fmt(row['lift_normalized'], 3)}",
             f"mejor en otro {_fmt(row['better_elsewhere'])}"]
    text = " · ".join(parts)
    if row["alerts"]:
        text += "<br>" + ", ".join(ALERTS[a][0] for a in row["alerts"])
    return text
