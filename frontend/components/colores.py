"""
Componente: colores con significado, iguales en toda la app.

Cada red social tiene un color fijo: Reddit es el mismo naranja en el Sankey,
en los filtros y en las tablas. Las redes sin color propio toman uno de reserva
según su posición, y el tópico sin dato usa un gris neutro.

Los colores de las redes y el del tópico sin dato son de identidad: los mismos
en el tema oscuro y en el claro, en tonos medios que se leen sobre los dos
fondos. La paleta de los gráficos y los colores del tema sí cambian con el
tema (`.streamlit/config.toml`): `chart_colors()` y `color_tema()`.

El tema activo sale de `st.context.theme`, que se actualiza en la corrida
siguiente al cambio: si alguien cambia de tema desde el menú, los gráficos lo
toman al próximo clic. El CSS no espera: usa las variables `--rt-*` de
components/ui.py, que cambian al instante.
"""

import streamlit as st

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

# La paleta de categorías de cada tema (`chartCategoricalColors` en
# .streamlit/config.toml). Streamlit se la pasa sola a las barras, pero no a las
# tortas de Plotly, que si no salen con los colores por defecto de Plotly.
_CHART_COLORS = {
    "dark": ["#7FB5E0", "#E0A458", "#8DB580", "#D9776A", "#A994C4", "#C7A76A", "#6FB59A"],
    "light": ["#3B7DB5", "#C9781F", "#5E9A4E", "#C2574A", "#8467B3", "#A88A3E", "#3E9A7C"],
}
# La secuencial de cada tema (`chartSequentialColors`), de lo que menos se
# destaca sobre el fondo a lo que más: en el oscuro, de oscuro a claro; en el
# claro, al revés. Sin las primeras, que casi se confunden con el fondo.
_CHART_SEQUENTIAL = {
    "dark": ["#315872", "#386785", "#427797", "#5087A8", "#6398B9", "#7FB5E0", "#A9CFEE"],
    "light": ["#B5CFE5", "#98BCDA", "#7BA8CE", "#5F94C1", "#4A82B4", "#3B72A3", "#2E6190", "#22507B"],
}
# Los colores con nombre de cada tema (`*Color` en config.toml), para lo que no
# los toma por nombre: las píldoras de una MultiselectColumn con "green" salen grises.
_COLOR_TEMA = {
    "dark": {"blue": "#7FB5E0", "orange": "#E0A458", "green": "#8DB580",
             "red": "#D9776A", "violet": "#A994C4", "gray": "#9A948A", "text": "#E9E5DD"},
    "light": {"blue": "#3B7DB5", "orange": "#B86A1E", "green": "#4F8A3F",
              "red": "#B5483A", "violet": "#7558A6", "gray": "#7A7368", "text": "#23201D"},
}


def tema() -> str:
    """"light" o "dark": el tema que está viendo esta sesión."""
    return "light" if st.context.theme.type == "light" else "dark"


def chart_colors() -> list[str]:
    return _CHART_COLORS[tema()]


def chart_sequential(n: int) -> list[str]:
    """`n` colores de la secuencial del tema, repartidos de punta a punta: para
    lo que tiene orden (los años), del primero, el más tenue, al último."""
    escala = _CHART_SEQUENTIAL[tema()]
    if n <= 1:
        return escala[-1:] * n
    return [escala[round(i * (len(escala) - 1) / (n - 1))] for i in range(n)]


def color_tema() -> dict[str, str]:
    return _COLOR_TEMA[tema()]


def color_red(nombre: str, posicion: int = 0) -> str:
    """El color de una red por su nombre. Las desconocidas, por su posición."""
    color = _PALETA.get(nombre.strip().lower())
    if color:
        return color
    reserva = _PALETA["_reserva"]
    return reserva[posicion % len(reserva)]
