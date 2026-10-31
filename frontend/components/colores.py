"""
Componente: colores con significado, iguales en toda la app.

Cada red social tiene un color fijo: Reddit es el mismo naranja en el Sankey,
en los filtros y en las tablas. Las redes sin color propio toman uno de reserva
según su posición, y el tópico sin dato usa un gris neutro.

Los colores de las redes van a tono con el tema (`.streamlit/config.toml`):
apagados, sobre el grafito.
"""

_PALETA = {
    "reddit": "#D9824A",
    "youtube": "#C9574E",
    "forobolso": "#8DB580",
    "gameover uruguay": "#A994C4",
    "uruguaymilitaria": "#A3A06A",
    "montevideo portal": "#7FB5E0",
    "_reserva": ["#C7A76A", "#6FB59A", "#B98AA0", "#8FA3B8"],
    "_topico": "#5E5A55",
}

TOPIC_COLOR = _PALETA["_topico"]

# La paleta de categorías del tema (`chartCategoricalColors` en
# .streamlit/config.toml). Streamlit se la pasa sola a las barras, pero no a las
# tortas de Plotly, que si no salen con los colores por defecto de Plotly.
CHART_COLORS = ["#7FB5E0", "#E0A458", "#8DB580", "#D9776A", "#A994C4", "#C7A76A", "#6FB59A"]
# Los colores con nombre del tema (`*Color` en config.toml), para lo que no los
# toma por nombre: las píldoras de una MultiselectColumn con "green" salen grises.
COLOR_TEMA = {"blue": "#7FB5E0", "orange": "#E0A458", "green": "#8DB580",
              "red": "#D9776A", "violet": "#A994C4", "gray": "#9A948A"}


def color_red(nombre: str, posicion: int = 0) -> str:
    """El color de una red por su nombre. Las desconocidas, por su posición."""
    color = _PALETA.get(nombre.strip().lower())
    if color:
        return color
    reserva = _PALETA["_reserva"]
    return reserva[posicion % len(reserva)]
