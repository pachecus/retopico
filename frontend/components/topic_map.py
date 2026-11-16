"""
Componente: el mapa de tópicos de un run, como un grafo.

Cada tópico es una burbuja del tamaño de sus mensajes y cada par de tópicos
relacionados, una línea más gruesa cuanto más fuerte es la relación. Se
dibujan **todos** los tópicos y **todas** las líneas: es una herramienta de
análisis, y recortar lo que se ve lleva a conclusiones que los datos no
dicen. Lo débil queda tenue, no afuera.

Tres medidas para las líneas:
- `palabras`: el coseno entre los pesos de las top 10 palabras de los dos
  tópicos, el mismo cálculo de la evaluación `topic_similarity` (que guarda
  sólo los 10 pares más parecidos; acá se calculan todos).
- `hilos`: en cuántos hilos tienen mensajes los dos.
- `hilos_rel`: lo mismo dividido por los hilos de cualquiera de los dos
  (Jaccard). Sin esto, los tópicos grandes comparten hilos con todos y las
  líneas sólo repiten su tamaño.

La posición de cada burbuja sale de una simulación de fuerzas
(Fruchterman-Reingold) con la medida elegida: las líneas tiran y las
burbujas se empujan, así que lo muy relacionado queda cerca. Es numpy puro
porque ni networkx ni scipy están en la imagen del frontend.

Funciones puras, sin Streamlit ni API, igual que `sankey.py`.
"""

import math
from itertools import combinations

import numpy as np
import plotly.graph_objects as go

MEASURES = {
    "palabras": "Palabras en común",
    "hilos": "Hilos en común",
    "hilos_rel": "Hilos en común, proporción",
}
MEASURE_HELP = {
    "palabras": "Coseno entre los pesos de las top 10 palabras de los dos tópicos, de 0 "
                "(no comparten ninguna) a 1 (las mismas con los mismos pesos). Mismo "
                "cálculo que la evaluación topic_similarity.",
    "hilos": "En cuántos hilos tienen mensajes los dos tópicos. Los tópicos grandes "
             "comparten hilos con casi todos: el grosor repite mucho su tamaño.",
    "hilos_rel": "De los hilos en los que aparece alguno de los dos tópicos, en qué "
                 "proporción aparecen los dos. Ejemplo: A está en 100 hilos, B en 40 y "
                 "comparten 30; alguno de los dos está en 100 + 40 − 30 = 110, así que "
                 "da 30 de 110 = 0,27. Va de 0 (nunca coinciden) a 1 (siempre van "
                 "juntos). Sirve porque los tópicos grandes comparten hilos con todos: "
                 "esto mide si dos tópicos suelen ir juntos, sin importar su tamaño "
                 "(es el índice de Jaccard).",
}
# Lo que se lee sin pasar el mouse, debajo de la tabla, con la proporción elegida.
PROPORTION_NOTE = ("**Proporción de hilos**: de los hilos en los que aparece alguno de "
                   "los dos tópicos, en cuántos aparecen los dos. 30 hilos en común "
                   "entre un tópico en 100 hilos y otro en 40 son 30 de 110 = 0,27.")
# Las que necesitan los mensajes del run en esta base.
THREAD_MEASURES = {"hilos", "hilos_rel"}

# Cuántas palabras de cada tópico entran en la similitud: las mismas que
# `topic_similarity` por defecto.
TOP_WORDS = 10

# Las líneas se agrupan en tantos escalones de grosor y opacidad: una traza
# por escalón y no una por línea, que con miles de pares traba el navegador.
EDGE_STEPS = 8
MIN_WIDTH, MAX_WIDTH = 0.4, 7.0
MIN_ALPHA, MAX_ALPHA = 0.04, 0.8

# Diámetro de las burbujas, en px, del tópico más chico al más grande.
MIN_SIZE, MAX_SIZE = 9, 60

# Alto del gráfico y cuántos px mide una unidad del layout: el layout
# separa las burbujas en esa escala, así que tienen que coincidir. Los ejes
# se ajustan a lo que ocupan las burbujas (ver `axis_ranges`).
HEIGHT = 820
PX_PER_UNIT = HEIGHT / 2.3
# Cuánto tira todo hacia el centro (ver `layout`).
GRAVITY = 2.0


# ── Medidas ───────────────────────────────────────────────────────────────────
def word_vectors(topics: list[dict], top_n: int = TOP_WORDS) -> dict[str, dict[str, float]]:
    """`{id_dt: {palabra: peso}}` con las top-N palabras de `keywords_dt`.

    Quedan afuera el grupo sin tópico y los tópicos sin pesos (guardados antes
    de `keywords_dt`, o todos en cero), igual que en `topic_similarity`.
    """
    vectors = {}
    for topic in topics:
        if topic.get("is_outlier_dt"):
            continue
        weights = {}
        for pair in (topic.get("keywords_dt") or [])[:top_n]:
            if pair and len(pair) > 1 and pair[1] is not None:
                weights[str(pair[0])] = float(pair[1])
        if weights and any(w for w in weights.values()):
            vectors[str(topic["id_dt"])] = weights
    return vectors


def similarity_edges(topics: list[dict], top_n: int = TOP_WORDS) -> list[dict]:
    """Todos los pares con similitud > 0: `{"a", "b", "value", "shared"}`."""
    vectors = word_vectors(topics, top_n)
    norms = {i: math.sqrt(sum(w * w for w in v.values())) for i, v in vectors.items()}
    edges = []
    for a, b in combinations(sorted(vectors, key=int), 2):
        shared = [w for w in vectors[a] if w in vectors[b]]
        if not shared:
            continue
        dot = sum(vectors[a][w] * vectors[b][w] for w in shared)
        value = dot / (norms[a] * norms[b])
        if value > 0:
            edges.append({"a": a, "b": b, "value": value, "shared": shared})
    return edges


def thread_edges(relations: dict, relative: bool) -> list[dict]:
    """Los pares de `/runs/{id}/topicos/relaciones`, con la cantidad de hilos
    o su Jaccard como `value`. Lleva las dos en `threads` y `jaccard`, y en
    `union` los hilos en los que aparece alguno de los dos."""
    per_topic = {str(k): v for k, v in (relations.get("hilos") or {}).items()}
    edges = []
    for pair in relations.get("pares") or []:
        a, b, both = str(pair["a"]), str(pair["b"]), pair["hilos"]
        union = per_topic.get(a, 0) + per_topic.get(b, 0) - both
        jaccard = both / union if union else 0.0
        edges.append({"a": a, "b": b, "value": jaccard if relative else float(both),
                      "threads": both, "jaccard": jaccard, "union": union})
    return edges


# ── Disposición ───────────────────────────────────────────────────────────────
def layout(ids: list[str], edges: list[dict], sizes: dict[str, float] | None = None,
           iterations: int = 300, seed: int = 7,
           gravity: float = GRAVITY) -> dict[str, tuple[float, float]]:
    """`{id: (x, y)}`, con Fruchterman-Reingold pesado y después sin burbujas
    encimadas.

    Las líneas tiran en proporción a su `value` (relativo al máximo) y todas
    las burbujas se empujan entre sí. La gravedad hacia el centro sostiene a
    los tópicos con líneas débiles: sin ella, uno casi suelto se va lejos y
    deja a todos los demás apretados en el medio. Con `sizes` (el diámetro en
    px de `node_sizes`) se separan al final las burbujas que se pisan, en la
    escala de `PX_PER_UNIT`. La semilla es fija: el mismo run con la misma
    medida da siempre el mismo dibujo.
    """
    n = len(ids)
    if n == 0:
        return {}
    if n == 1:
        return {ids[0]: (0.0, 0.0)}
    index = {i: k for k, i in enumerate(ids)}
    weights = np.zeros((n, n))
    for e in edges:
        if e["a"] in index and e["b"] in index:
            i, j = index[e["a"]], index[e["b"]]
            weights[i, j] = weights[j, i] = e["value"]
    if weights.max() > 0:
        weights /= weights.max()

    rng = np.random.default_rng(seed)
    pos = rng.uniform(-1, 1, (n, 2))
    k = 1 / math.sqrt(n)
    temperature = 0.1
    for step in range(iterations):
        delta = pos[:, None, :] - pos[None, :, :]
        dist = np.linalg.norm(delta, axis=-1)
        np.fill_diagonal(dist, 1.0)
        dist = np.maximum(dist, 1e-3)
        # Repulsión k²/d y atracción w·d²/k, las dos sobre la dirección del par.
        coef = k * k / dist ** 2 - weights * dist / k
        np.fill_diagonal(coef, 0.0)
        force = (coef[:, :, None] * delta).sum(axis=1) - gravity * pos
        length = np.maximum(np.linalg.norm(force, axis=1), 1e-9)
        pos += force / length[:, None] * np.minimum(length, temperature)[:, None]
        temperature = 0.1 * (1 - (step + 1) / iterations) + 0.002

    pos -= pos.mean(axis=0)
    pos /= np.abs(pos).max() or 1.0
    if sizes:
        pos = _separate(pos, np.array([sizes.get(i, MIN_SIZE) for i in ids]) / 2 / PX_PER_UNIT)
    return {i: (float(pos[index[i], 0]), float(pos[index[i], 1])) for i in ids}


def _separate(pos: np.ndarray, radius: np.ndarray, rounds: int = 300) -> np.ndarray:
    """Corre lo justo las burbujas que se pisan (con un margen), cada una la
    mitad del solapamiento. No toca las que no se tocan."""
    pos = pos.copy()
    need = (radius[:, None] + radius[None, :]) * 1.08
    for _ in range(rounds):
        delta = pos[:, None, :] - pos[None, :, :]
        dist = np.linalg.norm(delta, axis=-1)
        np.fill_diagonal(dist, np.inf)
        overlap = np.where(dist < need, need - dist, 0.0)
        if not overlap.any():
            break
        direction = delta / np.maximum(dist, 1e-9)[:, :, None]
        pos += (0.5 * overlap[:, :, None] * direction).sum(axis=1)
    return pos


def axis_ranges(positions: dict, sizes: dict[str, float]) -> tuple[list, list]:
    """Los rangos de x y de y justos para que entren todas las burbujas enteras."""
    if not positions:
        return [-1, 1], [-1, 1]
    pad = {i: sizes.get(i, MIN_SIZE) / 2 / PX_PER_UNIT * 1.15 for i in positions}
    xs = [(x - pad[i], x + pad[i]) for i, (x, _) in positions.items()]
    ys = [(y - pad[i], y + pad[i]) for i, (_, y) in positions.items()]
    return ([min(a for a, _ in xs), max(b for _, b in xs)],
            [min(a for a, _ in ys), max(b for _, b in ys)])


# ── Figura ────────────────────────────────────────────────────────────────────
def _rgba(hex_color: str, alpha: float) -> str:
    h = hex_color.lstrip("#")
    r, g, b = (int(h[i:i + 2], 16) for i in (0, 2, 4))
    return f"rgba({r},{g},{b},{alpha:.3f})"


def node_sizes(messages: dict[str, int | None]) -> dict[str, float]:
    """Diámetro de cada burbuja: el área es proporcional a los mensajes. Sin
    dato, el tamaño mínimo."""
    top = max((m for m in messages.values() if m), default=0)
    return {
        i: MIN_SIZE + (MAX_SIZE - MIN_SIZE) * math.sqrt(m / top) if m and top else MIN_SIZE
        for i, m in messages.items()
    }


def build_map(nodes: list[dict], positions: dict, edges: list[dict], *,
              edge_color: str, highlight_color: str, text_color: str,
              selected: str | None = None) -> go.Figure:
    """El grafo.

    `nodes`: `{"id", "label", "hover", "size", "color"}`. `edges`: `{"a", "b",
    "value", "hover"}`, todas: el grosor y la opacidad suben con `value`
    relativo al máximo. Con un tópico `selected`, sus líneas van encima en
    `highlight_color` y el resto se atenúa, sin sacar nada.
    """
    fig = go.Figure()
    top = max((e["value"] for e in edges), default=0) or 1.0

    # Una traza por escalón, de las más finas a las más gruesas: las fuertes
    # quedan encima.
    steps: list[tuple[list, list]] = [([], []) for _ in range(EDGE_STEPS)]
    chosen: list[tuple[dict, int]] = []
    mid_x, mid_y, mid_text = [], [], []
    for e in edges:
        if e["a"] not in positions or e["b"] not in positions:
            continue
        ratio = e["value"] / top
        step = min(int(ratio * EDGE_STEPS), EDGE_STEPS - 1)
        (xa, ya), (xb, yb) = positions[e["a"]], positions[e["b"]]
        if selected is not None and selected in (e["a"], e["b"]):
            chosen.append((e, step))
        else:
            xs, ys = steps[step]
            xs += [xa, xb, None]
            ys += [ya, yb, None]
        mid_x.append((xa + xb) / 2)
        mid_y.append((ya + yb) / 2)
        mid_text.append(e["hover"])

    dim = 0.45 if selected is not None else 1.0
    for step, (xs, ys) in enumerate(steps):
        if not xs:
            continue
        ratio = (step + 1) / EDGE_STEPS
        fig.add_trace(go.Scatter(
            x=xs, y=ys, mode="lines", hoverinfo="skip", showlegend=False,
            line=dict(width=MIN_WIDTH + (MAX_WIDTH - MIN_WIDTH) * ratio,
                      color=_rgba(edge_color, dim * (MIN_ALPHA + (MAX_ALPHA - MIN_ALPHA) * ratio))),
        ))
    for e, step in sorted(chosen, key=lambda c: c[1]):
        ratio = (step + 1) / EDGE_STEPS
        (xa, ya), (xb, yb) = positions[e["a"]], positions[e["b"]]
        fig.add_trace(go.Scatter(
            x=[xa, xb], y=[ya, yb], mode="lines", hoverinfo="skip", showlegend=False,
            line=dict(width=MIN_WIDTH + (MAX_WIDTH - MIN_WIDTH) * ratio,
                      color=_rgba(highlight_color, 0.35 + 0.6 * ratio)),
        ))

    # Un punto invisible en el medio de cada línea, para que tenga hover: el
    # de las trazas de líneas sólo se activa en sus puntas.
    fig.add_trace(go.Scatter(
        x=mid_x, y=mid_y, mode="markers", showlegend=False,
        marker=dict(size=7, color="rgba(0,0,0,0)"),
        hovertext=mid_text, hovertemplate="%{hovertext}<extra></extra>",
        customdata=[None] * len(mid_x),
    ))

    neighbours = {selected} if selected is not None else set()
    for e, _ in chosen:
        neighbours.update((e["a"], e["b"]))
    ordered = sorted(nodes, key=lambda nd: -nd["size"])  # las chicas encima
    fig.add_trace(go.Scatter(
        x=[positions[nd["id"]][0] for nd in ordered],
        y=[positions[nd["id"]][1] for nd in ordered],
        mode="markers+text",
        text=[nd["label"] for nd in ordered],
        textposition="middle center",
        textfont=dict(size=10, color=text_color),
        hovertext=[nd["hover"] for nd in ordered],
        hovertemplate="%{hovertext}<extra></extra>",
        customdata=[nd["id"] for nd in ordered],
        showlegend=False,
        marker=dict(
            size=[nd["size"] for nd in ordered],
            color=[nd["color"] for nd in ordered],
            opacity=[1.0 if selected is None or nd["id"] in neighbours else 0.35
                     for nd in ordered],
            line=dict(width=[3 if nd["id"] == selected else 1 for nd in ordered],
                      color=[highlight_color if nd["id"] == selected else "rgba(0,0,0,0.35)"
                             for nd in ordered]),
        ),
    ))

    x_range, y_range = axis_ranges(positions, {nd["id"]: nd["size"] for nd in nodes})
    fig.update_layout(
        height=HEIGHT,
        margin=dict(l=0, r=0, t=0, b=0),
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(0,0,0,0)",
        xaxis=dict(visible=False, range=x_range),
        yaxis=dict(visible=False, range=y_range, scaleanchor="x", scaleratio=1),
        dragmode="pan",
        hovermode="closest",
        separators=",.",
        clickmode="event+select",
    )
    return fig
