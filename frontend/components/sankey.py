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


def build_sankey(results: dict, level: str, top_forums: int | None = None) -> dict:
    """Nodos y flujos para `go.Sankey` a partir de `results_ev` de `source_flow`.

    `top_forums` deja los N foros con más mensajes y junta el resto en
    "Otros (red)", uno por red. Sin tope, con muchos foros el gráfico no se
    lee. Sólo aplica a los niveles que muestran foros.

    Devuelve un dict con `labels`, `node_colors`, `node_hover`, `source`,
    `target`, `value`, `link_colors` y `link_hover`, listos para el gráfico.
    """
    if level not in LEVELS:
        raise ValueError(f"Nivel desconocido: {level!r}")

    per_topic = results["per_topic"]
    sources = results["detail"]["sources"]
    forums = results["detail"]["forums"]

    source_color = {sm: PALETTE[i % len(PALETTE)] for i, sm in enumerate(sorted(sources, key=int))}

    forum_totals: Counter = Counter()
    for topic in per_topic.values():
        forum_totals.update(topic["per_forum"])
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
    for id_dt in sorted(per_topic, key=int):
        topic = per_topic[id_dt]
        target = ("topic", id_dt)
        if level == LEVEL_SOURCE:
            for sm, n in topic["per_source"].items():
                links[(("source", sm), target)] += n
        else:
            for id_f, n in topic["per_forum"].items():
                node = forum_node(id_f)
                links[(node, target)] += n
                if level == LEVEL_SOURCE_FORUM:
                    links[(("source", forums[id_f]["id_sm"]), node)] += n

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
            label, color = topic_label(numbers[key], topic["words"]), TOPIC_COLOR
            entropy = topic.get("source_entropy")
            hover = f"T{numbers[key]}: {', '.join(topic['words'])}"
            if entropy is not None:
                hover += f"<br>Reparto entre redes: {entropy:.2f} (0 = una sola red, 1 = parejo)"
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

    outflow: Counter = Counter()
    for (src, _), n in links.items():
        outflow[src] += n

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
