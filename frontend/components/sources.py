"""Componente compartido: las fuentes de un run (redes sociales y sus foros).

Un run guarda en `params_r["foros"]` la lista de `id_f` que incluye; sin la
clave entran todos. El estado de una red no se guarda: sale de comparar esa
lista con los foros que la red tiene.
"""

from html import escape

import streamlit as st

from components.api import fetch

# Los tres estados de una red frente a la selección, con el símbolo y el color
# con que se muestran. `✕` y no `X`: hay una red que se llama X.
TODOS = "todos"
ALGUNOS = "algunos"
NINGUNO = "ninguno"
SIMBOLO = {TODOS: "＋", ALGUNOS: "−", NINGUNO: "✕"}
COLOR = {TODOS: "green", ALGUNOS: "orange", NINGUNO: "red"}
# Los mismos tres colores para las tarjetas que se arman con HTML.
COLOR_HTML = {TODOS: "#4ade80", ALGUNOS: "#fb923c", NINGUNO: "#f87171"}


@st.cache_data(ttl=60, show_spinner=False)
def cargar_redes():
    """Las redes con sus foros, para armar el selector.

    `[{"id_sm", "red", "activa", "foros": [{"id_f", "nombre"}, ...]}, ...]`,
    en el orden de `/scraping/foros` (por red y por nombre de foro). Incluye
    las redes retiradas: ya no se recolectan, pero sus mensajes siguen siendo
    corpus.
    """
    foros, err = fetch("/scraping/foros")
    if err or not foros:
        return []
    redes: dict[int, dict] = {}
    for foro in foros:
        red = redes.setdefault(foro["id_sm"], {
            "id_sm": foro["id_sm"],
            "red": foro["red"],
            "activa": foro["red_activa"],
            "foros": [],
        })
        red["foros"].append({"id_f": foro["id_f"], "nombre": foro["nombre"]})
    return list(redes.values())


def estado_de_red(incluidos: int, total: int) -> str:
    """`TODOS`, `ALGUNOS` o `NINGUNO` según cuántos foros de la red entran."""
    if incluidos == 0:
        return NINGUNO
    return TODOS if incluidos == total else ALGUNOS


def marca(estado: str, texto: str = "") -> str:
    """El símbolo del estado, en su color, como markdown de Streamlit."""
    contenido = f"{SIMBOLO[estado]} {texto}".strip()
    return f"**:{COLOR[estado]}[{contenido}]**"


def fuentes_de_params(params: dict | None, redes: list[dict]) -> list[dict] | None:
    """Las fuentes de un run a partir de su `params_r` y el catálogo de
    `cargar_redes`, con la misma forma que el `sources` de la ficha:
    `[{"name_sm", "forums": [nombre, ...], "total"}, ...]`. None si el run no
    filtra por foro.

    Un `id_f` que ya no está en el catálogo se ignora: sólo se puede borrar un
    foro que no bajó ningún mensaje, así que no aportaba nada al run.
    """
    foros = (params or {}).get("foros")
    if foros is None:
        return None
    incluidos = set(foros)
    return [{
        "name_sm": red["red"],
        "forums": [f["nombre"] for f in red["foros"] if f["id_f"] in incluidos],
        "total": len(red["foros"]),
    } for red in redes]


def texto_fuentes(fuentes: list[dict] | None, html: bool = False) -> str:
    """El resumen de las fuentes de un run en una línea: cada red con su
    símbolo, y cuántos foros entraron si son sólo algunos.

    `fuentes` es el `sources` de la ficha o lo que arma `fuentes_de_params`.
    Markdown de Streamlit por defecto; `html=True` para las tarjetas armadas
    con HTML, donde ese markdown no se interpreta.
    """
    if fuentes is None:
        return "todas"
    partes = []
    for red in fuentes:
        incluidos, total = len(red["forums"]), red["total"]
        estado = estado_de_red(incluidos, total)
        detalle = f"{incluidos} de {total}" if estado == ALGUNOS else ""
        if html:
            simbolo = f"{SIMBOLO[estado]} {detalle}".strip()
            partes.append(
                f"{escape(str(red['name_sm']))} "
                f"<strong style='color:{COLOR_HTML[estado]}'>{simbolo}</strong>"
            )
        else:
            partes.append(f"{_literal(red['name_sm'])} {marca(estado, detalle)}")
    return " · ".join(partes) or "ninguna"


def _literal(texto: str) -> str:
    """Un nombre de foro o de red para usar en una etiqueta, que Streamlit lee
    como markdown: sin esto, un `$` abre una fórmula y un `_` una cursiva."""
    return "".join(f"\\{c}" if c in "\\`*_[]$~:#" else c for c in str(texto))


def _al_cambiar_foro(prefix: str, id_f: int) -> None:
    excluidos = st.session_state[f"{prefix}_foros_excluidos"]
    if st.session_state[f"{prefix}_foro_{id_f}"]:
        excluidos.discard(id_f)
    else:
        excluidos.add(id_f)


def _al_cambiar_red(prefix: str, id_sm: int, ids: list[int]) -> None:
    excluidos = st.session_state[f"{prefix}_foros_excluidos"]
    if st.session_state[f"{prefix}_red_{id_sm}"]:
        excluidos.difference_update(ids)
    else:
        excluidos.update(ids)


def selector_fuentes(redes: list[dict], prefix: str) -> list[int] | None:
    """Dibuja el selector de fuentes y devuelve los `id_f` incluidos.

    Devuelve None cuando no se descartó nada: es "todos los foros", y así se
    guarda —sin la clave— para que un run sin filtro siga significando el
    corpus entero. Una lista vacía es que se descartó todo.

    Una fila por red: la casilla incluye o descarta la red entera de un clic, y
    el expander de al lado tiene una casilla por foro para elegir sueltos.

    Lo elegido vive en `{prefix}_foros_excluidos` y no en las casillas: sus
    etiquetas cambian con el estado, y Streamlit puede tratar una casilla con
    otra etiqueta como una nueva y perderle el valor. Cada casilla se pinta
    desde ese conjunto y lo actualiza al cambiar. Se guardan los excluidos y no
    los incluidos para que un foro que aparezca a mitad de la sesión entre por
    defecto, igual que al abrir la página.
    """
    state = st.session_state
    excluidos = state.setdefault(f"{prefix}_foros_excluidos", set())

    todos = [f["id_f"] for red in redes for f in red["foros"]]
    # Un foro borrado mientras estaba excluido no puede quedar contando.
    excluidos.intersection_update(todos)

    titulo, restablecer = st.columns([4, 1])
    titulo.markdown(
        f"**Fuentes** · {len(todos) - len(excluidos)} de {len(todos)} foros incluidos"
    )
    if excluidos:
        restablecer.button(
            "Incluir todas", key=f"{prefix}_fuentes_todas", use_container_width=True,
            on_click=excluidos.clear,
        )

    for red in redes:
        ids = [f["id_f"] for f in red["foros"]]
        incluidos = sum(1 for id_f in ids if id_f not in excluidos)
        estado = estado_de_red(incluidos, len(ids))
        detalle = f"{incluidos} de {len(ids)}" if estado == ALGUNOS else ""
        retirada = "" if red["activa"] else " (retirada)"

        col_red, col_foros = st.columns([1, 3])
        key_red = f"{prefix}_red_{red['id_sm']}"
        state[key_red] = estado == TODOS
        col_red.checkbox(
            f"**{_literal(red['red'])}**{retirada}: {marca(estado, detalle)}",
            key=key_red,
            on_change=_al_cambiar_red,
            args=(prefix, red["id_sm"], ids),
            help="Incluye o descarta todos los foros de la red.",
        )
        # Etiqueta fija: un expander se cierra si le cambia el texto.
        with col_foros.expander(f"Foros de {_literal(red['red'])} ({len(ids)})"):
            columnas = st.columns(3)
            for i, foro in enumerate(red["foros"]):
                key_foro = f"{prefix}_foro_{foro['id_f']}"
                incluido = foro["id_f"] not in excluidos
                state[key_foro] = incluido
                columnas[i % 3].checkbox(
                    f"{marca(TODOS if incluido else NINGUNO)} {_literal(foro['nombre'])}",
                    key=key_foro,
                    on_change=_al_cambiar_foro,
                    args=(prefix, foro["id_f"]),
                )

    if not excluidos:
        return None
    return sorted(id_f for id_f in todos if id_f not in excluidos)
