"""
Componente: del resultado de `source_flow` a los arreglos de un Sankey.

Función pura, sin Streamlit ni API, para poder probarla con un dict armado a
mano. La página sólo le pasa `results_ev` y dibuja lo que devuelve.
"""

from collections import Counter

# Niveles del gráfico: qué columnas se muestran a la izquierda del tópico.
LEVEL_SOURCE = "source"                # Red → Tópico
LEVEL_FORUM = "forum"                  # Foro → Tópico
LEVEL_SOURCE_FORUM = "source_forum"    # Red → Foro → Tópico
LEVELS = {
    LEVEL_SOURCE: "Red → Tópico",
    LEVEL_FORUM: "Foro → Tópico",
    LEVEL_SOURCE_FORUM: "Red → Foro → Tópico",
}

# Una por red; los foros y los flujos heredan el color de su red.
PALETTE = ["#8e7cc3", "#e06666", "#f6b26b", "#93c47d", "#6fa8dc",
           "#c27ba0", "#ffd966", "#76a5af"]
TOPIC_COLOR = "#64748b"

# Cuántas palabras del tópico van en la etiqueta del nodo. Todas no entran:
# el nombre completo va en el hover.
LABEL_WORDS = 3


def _rgba(hex_color: str, alpha: float) -> str:
    h = hex_color.lstrip("#")
    r, g, b = (int(h[i:i + 2], 16) for i in (0, 2, 4))
    return f"rgba({r},{g},{b},{alpha})"


def topic_numbers(per_topic: dict) -> dict[str, int]:
    """`{id_dt: n}` con n de 1 a K, en el orden del modelo. `T3` le dice más
    a alguien que mira el gráfico que `id_dt 543`."""
    return {id_dt: i + 1 for i, id_dt in enumerate(sorted(per_topic, key=int))}


def topic_label(number: int, words: list[str]) -> str:
    return f"T{number} · {', '.join(words[:LABEL_WORDS])}"


def build_sankey(results: dict, level: str, top_forums: int | None = None,
                 topics: set[str] | None = None, networks: set[str] | None = None,
                 topic_colors: dict[str, str] | None = None,
                 topic_extra_hover: dict[str, str] | None = None) -> dict:
    """Nodos y flujos para `go.Sankey` a partir de `results_ev` de `source_flow`.

    `top_forums` deja los N foros con más mensajes y junta el resto en
    "Otros (red)", uno por red. Sin tope, con muchos foros el gráfico no se
    lee. Sólo aplica a los niveles que muestran foros, y cuenta sólo lo que
    queda después de los filtros.

    `topics` (`id_dt`) y `networks` (`id_sm`) dejan sólo esos tópicos y esas
    redes; None es todos. El porcentaje del hover de cada flujo se sigue
    calculando sobre todo lo que sale de su origen, sin filtrar: "12 % de
    Reddit" quiere decir de todo Reddit, no de lo que quedó visible.

    `topic_colors` y `topic_extra_hover` (`{id_dt: ...}`) cambian el color del
    nodo de cada tópico y suman una línea a su hover, para mostrar una
    métrica de calidad en el mismo gráfico.

    Devuelve un dict con `labels`, `node_colors`, `node_hover`, `source`,
    `target`, `value`, `link_colors` y `link_hover`, listos para el gráfico.
    """
    if level not in LEVELS:
        raise ValueError(f"Nivel desconocido: {level!r}")

    per_topic = results["per_topic"]
    sources = results["detail"]["sources"]
    forums = results["detail"]["forums"]
    topic_colors = topic_colors or {}
    topic_extra_hover = topic_extra_hover or {}

    source_color = {sm: PALETTE[i % len(PALETTE)] for i, sm in enumerate(sorted(sources, key=int))}

    def visible(id_dt: str, id_sm: str) -> bool:
        return ((topics is None or id_dt in topics)
                and (networks is None or id_sm in networks))

    forum_totals: Counter = Counter()
    for id_dt, topic in per_topic.items():
        forum_totals.update({
            id_f: n for id_f, n in topic["per_forum"].items()
            if visible(id_dt, forums[id_f]["id_sm"])
        })
    kept = (
        {f for f, _ in forum_totals.most_common(top_forums)}
        if top_forums is not None else set(forum_totals)
    )

    def forum_node(id_f: str) -> tuple:
        # Los foros que no entran en el tope se juntan por red, no en un solo
        # "Otros": así el flujo sigue diciendo de qué red viene.
        return ("forum", id_f) if id_f in kept else ("others", forums[id_f]["id_sm"])

    numbers = topic_numbers(per_topic)
    links: Counter = Counter()
    # Lo que sale de cada nodo de origen sin filtrar, para el porcentaje del
    # hover. Se arma en la misma pasada que `links`.
    outflow: Counter = Counter()

    def add_link(src: tuple, dst: tuple, n: int, keep: bool) -> None:
        outflow[src] += n
        if keep:
            links[(src, dst)] += n

    for id_dt in sorted(per_topic, key=int):
        topic = per_topic[id_dt]
        target = ("topic", id_dt)
        if level == LEVEL_SOURCE:
            for sm, n in topic["per_source"].items():
                add_link(("source", sm), target, n, visible(id_dt, sm))
        else:
            for id_f, n in topic["per_forum"].items():
                sm = forums[id_f]["id_sm"]
                keep = visible(id_dt, sm)
                node = forum_node(id_f)
                add_link(node, target, n, keep)
                if level == LEVEL_SOURCE_FORUM:
                    add_link(("source", sm), node, n, keep)

    # Los nodos se crean en el orden en que aparecen: primero los de la
    # izquierda, después los tópicos, que es como los ubica plotly.
    node_index: dict[tuple, int] = {}
    labels, node_colors, node_hover = [], [], []

    def add_node(node: tuple) -> int:
        if node in node_index:
            return node_index[node]
        kind, key = node
        if kind == "source":
            label, color = sources[key], source_color[key]
            hover = label
        elif kind == "forum":
            sm = forums[key]["id_sm"]
            label, color = forums[key]["name"], source_color[sm]
            hover = f"{label} ({sources[sm]})"
        elif kind == "others":
            label, color = f"Otros ({sources[key]})", source_color[key]
            hover = f"Foros de {sources[key]} fuera del top"
        else:
            topic = per_topic[key]
            label = topic_label(numbers[key], topic["words"])
            color = topic_colors.get(key, TOPIC_COLOR)
            entropy = topic.get("source_entropy")
            hover = f"T{numbers[key]}: {', '.join(topic['words'])}"
            if entropy is not None:
                hover += f"<br>Reparto entre redes: {entropy:.2f} (0 = una sola red, 1 = parejo)"
            if key in topic_extra_hover:
                hover += f"<br>{topic_extra_hover[key]}"
        node_index[node] = len(labels)
        labels.append(label)
        node_colors.append(color)
        node_hover.append(hover)
        return node_index[node]

    for kind_order in ("source", "forum", "others", "topic"):
        for src, dst in links:
            for node in (src, dst):
                if node[0] == kind_order:
                    add_node(node)

    source_idx, target_idx, values, link_colors, link_hover = [], [], [], [], []
    for (src, dst), n in links.items():
        source_idx.append(node_index[src])
        target_idx.append(node_index[dst])
        values.append(n)
        # El flujo toma el color de la red de donde sale.
        link_colors.append(_rgba(node_colors[node_index[src]], 0.45))
        share = 100 * n / outflow[src]
        origin = labels[node_index[src]]
        link_hover.append(
            f"{origin} → {labels[node_index[dst]]}<br>"
            f"{n:,} mensajes ({share:.1f}% de {origin})"
        )

    return {
        "labels": labels,
        "node_colors": node_colors,
        "node_hover": node_hover,
        "source": source_idx,
        "target": target_idx,
        "value": values,
        "link_colors": link_colors,
        "link_hover": link_hover,
    }
