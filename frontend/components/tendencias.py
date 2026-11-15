"""
Componente: tendencias de temas en el tiempo (ridgeline y ranking)
==================================================================
Tres figuras para ver qué temas pesaron más y cuándo, a partir de una tabla con
una fila por tema y una columna por período (días, semanas o ventanas):

- **Ridgeline**: una fila por tema con su volumen como una montaña a lo largo del
  tiempo. Las filas se enciman un poco para que entren muchas en poco alto. Con
  la escala común se compara el peso de los temas; con la propia de cada fila, la
  forma (cuándo se enciende cada uno), aunque sea chico.
- **Mapa de calor**: tema × período con el número escrito en cada celda, para
  leer exactamente cuántos mensajes tuvo cada tema en cada día.
- **Ranking** (bump chart): el puesto de cada tema en cada período. Muestra quién
  lidera y cuándo cambia el orden, no cuánto más grande es uno que otro.

No usa Streamlit, salvo el tema de colores y `selector_de_resaltados`, así se
puede probar sola.
"""

from __future__ import annotations

from datetime import date

import numpy as np
import pandas as pd
import plotly.graph_objects as go

from components import colores

# Cuánto sube la montaña más alta de una fila, en filas: con más de 1, se encima
# con la de arriba.
ENCIMADO = 1.7
# Hasta esta cantidad de temas, el ranking pinta un color por tema (los de la
# paleta del tema); con más, el color pasa a decir el tamaño (ver `ranking`).
MAX_COLORES = len(colores._CHART_COLORS["dark"])

PERIODOS = {"D": "Día", "W": "Semana", "MS": "Mes"}


def _tema() -> str:
    try:
        return colores.tema()
    except Exception:
        return "dark"


# El fondo de la página en cada tema (`backgroundColor` de .streamlit/config.toml).
FONDO = {"dark": "#1C1B1A", "light": "#F7F4EE"}


def _fondo() -> str:
    return FONDO[_tema()]


def _mezcla(hex_: str, alfa: float) -> str:
    """El color con `alfa` sobre el fondo, ya mezclado: opaco, así la montaña de
    una fila tapa limpio la cola de la de arriba en vez de sumarse."""
    a = [int(hex_[i:i + 2], 16) for i in (1, 3, 5)]
    f = [int(_fondo()[i:i + 2], 16) for i in (1, 3, 5)]
    return "#" + "".join(f"{round(x * alfa + y * (1 - alfa)):02X}" for x, y in zip(a, f))


def _texto_sobre(fraccion: float) -> str:
    """Negro o blanco, el que se lea mejor sobre el tono de la escala secuencial
    en esa fracción (0 a 1). Como `evolucion._texto_sobre`."""
    pasos = colores._CHART_SEQUENTIAL[_tema()]
    fondo = pasos[round(min(max(fraccion, 0.0), 1.0) * (len(pasos) - 1))]
    r, g, b = (int(fondo[i:i + 2], 16) / 255 for i in (1, 3, 5))
    return "#111111" if 0.2126 * r + 0.7152 * g + 0.0722 * b > 0.5 else "#FFFFFF"


def _miles(n: float) -> str:
    return f"{int(round(n)):,}".replace(",", ".")


def _valor(v: float, porcentaje: bool) -> str:
    return f"{v:.1f} %".replace(".", ",") if porcentaje else f"{_miles(v)} mensajes"


def periodo_sugerido(dias: int) -> str:
    """Día hasta dos meses, semana hasta un año, mes después: así quedan entre
    unos pocos y unos 60 puntos, que es lo que se lee en el eje."""
    if dias <= 62:
        return "D"
    if dias <= 400:
        return "W"
    return "MS"


def agrupar(por_dia: pd.DataFrame, periodo: str) -> pd.DataFrame:
    """De una tabla tema × día (columnas `datetime`) a tema × período, sumando.
    Los períodos sin mensajes quedan en 0, así el eje no tiene huecos."""
    if por_dia.empty:
        return por_dia
    if periodo == "D":
        rango = pd.date_range(por_dia.columns.min(), por_dia.columns.max(), freq="D")
        return por_dia.reindex(columns=rango, fill_value=0)
    # Cada día a su lunes (semana) o a su día 1 (mes).
    if periodo == "W":
        claves = por_dia.columns - pd.to_timedelta(por_dia.columns.weekday, unit="D")
        rango = pd.date_range(claves.min(), claves.max(), freq="7D")
    else:
        claves = por_dia.columns.to_period("M").to_timestamp()
        rango = pd.date_range(claves.min(), claves.max(), freq="MS")
    return por_dia.T.groupby(claves).sum().T.reindex(columns=rango, fill_value=0)


def etiquetas_de_periodos(columnas: pd.DatetimeIndex, periodo: str) -> list[str]:
    meses = ["ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic"]
    if periodo == "MS":
        return [f"{meses[c.month - 1]} {c.year}" for c in columnas]
    dias = ["lun", "mar", "mié", "jue", "vie", "sáb", "dom"]
    if periodo == "W":
        return [f"sem. {c.day} {meses[c.month - 1]}" for c in columnas]
    return [f"{dias[c.weekday()]} {c.day} {meses[c.month - 1]}" for c in columnas]


def rango_de_periodo(inicio: pd.Timestamp, periodo: str) -> tuple[date, date]:
    """El primer y el último día (los dos incluidos) del período que empieza en
    `inicio`, una columna de `agrupar`: ese día, su semana de lunes a domingo o
    su mes entero."""
    if periodo == "W":
        fin = inicio + pd.Timedelta(days=6)
    elif periodo == "MS":
        fin = inicio + pd.offsets.MonthEnd(0)
    else:
        fin = inicio
    return inicio.date(), fin.date()


def ridgeline(tabla: pd.DataFrame, etiquetas_x: list[str], porcentaje: bool = False,
              escala_comun: bool = True, color: str = "blue") -> go.Figure:
    """Una montaña por fila de `tabla` (de arriba abajo, en su orden).

    `tabla`: índice = nombre de cada tema, columnas = períodos (en el orden de
    `etiquetas_x`), valores = mensajes o porcentaje (`porcentaje`). Con
    `escala_comun`, la montaña más alta de toda la tabla ocupa `ENCIMADO`
    filas; si no, la de cada fila.
    """
    tono = colores._COLOR_TEMA[_tema()][color]
    fondo = _fondo()
    fig = go.Figure()
    n = len(tabla)
    if n == 0:
        return fig
    maximo_comun = float(tabla.to_numpy().max()) or 1.0
    xs = list(range(len(etiquetas_x)))
    # De arriba abajo: cada fila nueva se dibuja encima de la anterior, así la
    # montaña de una fila tapa la cola de la de arriba y no al revés.
    for i, (nombre, fila) in enumerate(tabla.iterrows()):
        base = n - 1 - i
        valores = fila.to_numpy(dtype=float)
        maximo = maximo_comun if escala_comun else (float(valores.max()) or 1.0)
        alto = [base + ENCIMADO * v / maximo for v in valores]
        fig.add_scatter(x=xs, y=[base] * len(xs), mode="lines", line=dict(width=0),
                        hoverinfo="skip", showlegend=False)
        fig.add_scatter(
            x=xs, y=alto, mode="lines", fill="tonexty", line=dict(color=fondo, width=1.5, shape="spline",
                                                                    smoothing=0.8),
            fillcolor=_mezcla(tono, 0.45 + 0.45 * (1 - i / max(n - 1, 1))),
            customdata=[[etiquetas_x[k], _valor(valores[k], porcentaje)] for k in xs],
            hovertemplate=f"<b>{nombre}</b><br>%{{customdata[0]}}<br>%{{customdata[1]}}<extra></extra>",
            showlegend=False, name=str(nombre),
        )
    fig.update_layout(
        height=max(260, 34 * n + 90), margin=dict(l=10, r=10, t=20, b=10), separators=",.",
        paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)", hovermode="closest",
        yaxis=dict(tickvals=[n - 1 - i for i in range(n)], ticktext=[str(x) for x in tabla.index],
                   showgrid=True, zeroline=False, range=[-0.3, n - 1 + ENCIMADO + 0.2], fixedrange=True),
        xaxis=dict(tickvals=xs, ticktext=etiquetas_x, showgrid=False, zeroline=False,
                   range=[-0.3, len(xs) - 0.7], tickangle=0 if len(xs) <= 10 else -45),
    )
    return fig


def mapa_de_calor(tabla: pd.DataFrame, etiquetas_x: list[str], porcentaje: bool = False,
                  totales: list[float] | None = None, escala_por_fila: bool = False,
                  seleccion: tuple[str, int, int] | None = None) -> go.Figure:
    """Una fila por tema y una columna por período, con el valor escrito en la
    celda: para leer el número exacto de cada tema en cada día. El color es
    secuencial (más fuerte, más mensajes) y la celda en 0 queda sin color.

    `totales`: el total de cada período, que va debajo de su etiqueta.

    Con `escala_por_fila`, el color de cada fila va de 0 a su propio máximo: el
    mejor período de un tema chico se ve tan fuerte como el de uno grande, y dos
    filas ya no se comparan por el color. El texto y el hover siguen diciendo el
    valor real, y el hover suma el máximo del tema.

    Las celdas de un mapa de calor no se eligen con un clic en Plotly: encima va
    un punto invisible por celda, que recibe el hover y el clic (como
    `evolucion.mapa_de_eventos`); `celda_clickeada` lee cuál. `seleccion`,
    `(tema, primera columna, última columna)`: las celdas de esa fila que van
    marcadas con un borde, una o varias seguidas.
    """
    pasos = colores._CHART_SEQUENTIAL[_tema()]
    escala = [[0, "rgba(0,0,0,0)"]] + [[max(0.001, i / (len(pasos) - 1)), c] for i, c in enumerate(pasos)]
    fig = go.Figure()
    if tabla.empty:
        return fig
    valores = tabla.to_numpy(dtype=float)
    maximos = valores.max(axis=1, keepdims=True)
    # Una fila toda en 0 se divide por 1 y queda en 0: sin color.
    z = valores / np.where(maximos > 0, maximos, 1.0) if escala_por_fila else valores
    textos = [[(f"{v:.1f}".replace(".", ",") if porcentaje else _miles(v)) if v else "" for v in fila]
              for fila in valores]
    ejes = etiquetas_x if totales is None else [f"{e}<br><b>{_valor(t, False)}</b>".replace(" mensajes", "")
                                               for e, t in zip(etiquetas_x, totales)]
    columnas = len(etiquetas_x)
    filas = [str(i) for i in tabla.index]
    fig.add_heatmap(
        z=z, x=list(range(columnas)), y=filas, colorscale=escala, zmin=0,
        zmax=1 if escala_por_fila else None, hoverinfo="skip",
        xgap=2, ygap=2, showscale=False,
    )
    # El punto invisible de cada celda: hover y clic. `selected`/`unselected` fijos:
    # si no, al clickear uno Plotly apaga los demás.
    invisible = dict(marker=dict(opacity=0))
    fig.add_scatter(
        x=[j for _ in filas for j in range(columnas)],
        y=[fila for fila in filas for _ in range(columnas)],
        mode="markers", marker=dict(symbol="square", size=22, opacity=0),
        selected=invisible, unselected=invisible, showlegend=False,
        customdata=[[etiquetas_x[j], _valor(v, porcentaje), _valor(maximo, porcentaje), nombre, j]
                    for nombre, fila, maximo in zip(filas, valores, maximos[:, 0]) for j, v in enumerate(fila)],
        hovertemplate="<b>%{customdata[3]}</b><br>%{customdata[0]}<br>%{customdata[1]}"
                      + ("<br>máximo del tema: %{customdata[2]}" if escala_por_fila else "")
                      + "<br><i>Clic para ver sus mensajes</i><extra></extra>",
    )
    if seleccion is not None and seleccion[0] in filas:
        i = filas.index(seleccion[0])
        primera, ultima = max(seleccion[1], 0), min(seleccion[2], columnas - 1)
        if primera <= ultima:
            fig.add_shape(type="rect", x0=primera - 0.5, x1=ultima + 0.5, y0=i - 0.5, y1=i + 0.5,
                          line=dict(color=colores._COLOR_TEMA[_tema()]["text"], width=2))
    # El número va aparte para elegir su color: el de Plotly queda gris claro sobre
    # los tonos medios y claros, y con escala por fila hay celdas claras en todas
    # las filas. Una traza por color, no una anotación por celda: con cientos de
    # temas serían miles. Con muchas columnas no entra y lo dice el hover.
    if columnas <= 24:
        tope = float(z.max()) or 1.0
        celdas: dict[str, tuple[list, list, list]] = {}
        for i, fila in enumerate(filas):
            for j in range(columnas):
                if textos[i][j]:
                    xs, ys, ts = celdas.setdefault(_texto_sobre(z[i, j] / tope), ([], [], []))
                    xs.append(j)
                    ys.append(fila)
                    ts.append(textos[i][j])
        for color, (xs, ys, ts) in celdas.items():
            fijo = dict(textfont=dict(color=color))
            fig.add_scatter(x=xs, y=ys, text=ts, mode="text", textfont=dict(size=11, color=color),
                            selected=fijo, unselected=fijo, hoverinfo="skip", showlegend=False)
    fig.update_layout(
        height=max(240, 26 * len(tabla) + 110), margin=dict(l=10, r=10, t=10, b=10), separators=",.",
        paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)", hovermode="closest",
        yaxis=dict(autorange="reversed", showgrid=False, fixedrange=True),
        xaxis=dict(tickvals=list(range(columnas)), ticktext=ejes, side="bottom", showgrid=False,
                   tickangle=0 if columnas <= 10 else -45),
    )
    return fig


def celda_clickeada(estado) -> tuple[str, int] | None:
    """La celda `(tema, columna)` clickeada en `mapa_de_calor`, del estado que
    Streamlit guarda para el gráfico. None si no hay ninguna."""
    try:
        puntos = estado["selection"]["points"] if estado else []
    except (KeyError, TypeError):
        return None
    for punto in puntos:
        datos = punto.get("customdata")
        if isinstance(datos, list) and len(datos) == 5:
            return str(datos[3]), int(datos[4])
    return None


def ranking(tabla: pd.DataFrame, mostrar: list, etiquetas_x: list[str], porcentaje: bool = False,
            resaltados: list | None = None, tabla_total: pd.DataFrame | None = None) -> go.Figure:
    """El puesto de los temas de `mostrar` en cada período, entre todas las
    filas de `tabla` (no solo las mostradas). Si no se muestran todos, un tema
    que cae más abajo del último puesto que se ve queda en la fila «más abajo».

    Para ordenar una página de temas entre sí, `tabla` son solo esos temas y
    `tabla_total` todos: el eje dice el puesto en la página y el hover suma el
    puesto entre todos.

    Hasta `MAX_COLORES` temas, uno por color de la paleta. Con más, los colores
    se repetirían y dos temas se confundirían: ahí el color dice el tamaño del
    tema en todo el período (más fuerte, más grande) y lo identifican el nombre
    a la derecha y el hover.

    Con `resaltados`, esos temas van encima, más gruesos y con un color cada
    uno, y el resto queda en gris tenue: para seguir uno o pocos en la maraña.
    Cada punto lleva el nombre de su tema en `customdata[3]`, para saber cuál
    se clickeó (`punto_clickeado`).
    """
    texto = colores._COLOR_TEMA[_tema()]["text"]
    gris = colores._COLOR_TEMA[_tema()]["gray"]
    resaltados = [r for r in (resaltados or []) if r in set(mostrar)]
    fondo = _fondo()
    fig = go.Figure()
    mostrar = list(mostrar)
    if not mostrar or tabla.empty:
        return fig
    n = len(mostrar)
    if n <= MAX_COLORES:
        tonos = colores._CHART_COLORS[_tema()][:n]
    else:
        escala = colores._CHART_SEQUENTIAL[_tema()]
        # El primero (el más grande) con el tono que más se destaca.
        tonos = [escala[round((1 - k / (n - 1)) * (len(escala) - 1))] for k in range(n)]
    # Puesto 1 = más mensajes. Los empates (sobre todo en 0) se desempatan por el
    # orden de la tabla, así cada tema tiene su fila y los nombres no se pisan.
    puestos = tabla.rank(axis=0, ascending=False, method="first")
    puestos_total = (tabla_total.rank(axis=0, ascending=False, method="first")
                     if tabla_total is not None else None)
    todos = n >= len(tabla)
    tope = len(tabla) if todos else n + 1
    xs = list(range(len(etiquetas_x)))
    denso = tope > 12
    paso = 22 if denso else 44
    color_resaltado = {r: colores._CHART_COLORS[_tema()][i % MAX_COLORES] for i, r in enumerate(resaltados)}
    # Los resaltados al final, así quedan dibujados encima de los demás.
    orden = [k for k, m in enumerate(mostrar) if m not in color_resaltado] +             [mostrar.index(r) for r in resaltados]
    for k in orden:
        nombre = mostrar[k]
        reales = puestos.loc[nombre].to_numpy(dtype=int)
        valores = tabla.loc[nombre].to_numpy(dtype=float)
        # Sin mensajes en un período, el tema no está: no tiene puesto y la
        # línea se corta ahí (si no, los empates en 0 dibujarían saltos falsos).
        ys = [min(p, tope) if v > 0 else None for p, v in zip(reales, valores)]
        destacado = nombre in color_resaltado
        apagado = bool(resaltados) and not destacado
        c = color_resaltado[nombre] if destacado else (_mezcla(gris, 0.35) if apagado else tonos[k])
        ancho = 4 if destacado else (1.5 if apagado else (2 if denso else 3))
        punto = 11 if destacado else (5 if apagado else (7 if denso else 10))
        # Una S entre cada par de puntos (smoothstep): suave como una spline,
        # pero sin pasarse del puesto de arriba ni del de abajo.
        curva_x, curva_y = [], []
        for j in range(len(xs) - 1):
            if ys[j] is None or ys[j + 1] is None:
                curva_x.append(None)
                curva_y.append(None)
                continue
            for t in [i / 16 for i in range(16)]:
                s = t * t * (3 - 2 * t)
                curva_x.append(xs[j] + t)
                curva_y.append(ys[j] + (ys[j + 1] - ys[j]) * s)
        curva_x.append(xs[-1])
        curva_y.append(ys[-1])
        fig.add_scatter(x=curva_x, y=curva_y, mode="lines", line=dict(color=c, width=ancho),
                        hoverinfo="skip", showlegend=False)
        fig.add_scatter(
            x=xs, y=ys, mode="markers", name=str(nombre),
            marker=dict(size=punto, color=c, line=dict(color=fondo, width=1.5 if denso or apagado else 2)),
            # Sin esto, al clickear un punto Plotly apaga todos los demás.
            selected=dict(marker=dict(opacity=1)), unselected=dict(marker=dict(opacity=1)),
            customdata=[[etiquetas_x[j], int(reales[j]), _valor(valores[j], porcentaje), str(nombre),
                         int(puestos_total.loc[nombre].iloc[j]) if puestos_total is not None else None]
                        for j in xs],
            hovertemplate=(f"<b>{nombre}</b><br>%{{customdata[0]}}<br>puesto %{{customdata[1]}} de {len(tabla)}"
                           + (f" en la página · %{{customdata[4]}}.º de {len(tabla_total)}"
                              if puestos_total is not None else "")
                           + "<br>%{customdata[2]}<extra></extra>"),
            showlegend=False,
        )
        # Nombre a la derecha, solo si el tema llega al último período: se lee
        # sin leyenda. Los que terminan antes caerían en el medio, encima de
        # otras líneas; a esos los nombra el hover. En la fila «más abajo»
        # pueden caer varios: ahí tampoco va. Un resaltado se nombra siempre, en
        # el último período en que está.
        ultimo = max((j for j in xs if ys[j] is not None), default=None)
        if destacado and ultimo is not None:
            fig.add_annotation(x=xs[ultimo], y=ys[ultimo], text=f"<b>{nombre}</b>", showarrow=False,
                               xanchor="left", xshift=10, font=dict(color=c, size=12),
                               bgcolor=fondo if ultimo < xs[-1] else None)
        elif ys[-1] is not None and (ys[-1] < tope or todos):
            fig.add_annotation(x=xs[-1], y=ys[-1], text=str(nombre), showarrow=False, xanchor="left",
                               xshift=10, font=dict(color=_mezcla(texto, 0.4) if apagado else texto,
                                                    size=11 if denso else 12))
    marcas = list(range(1, tope + 1)) if not denso else [1] + list(range(5, tope + 1, 5))
    nombres_marcas = [f"{p}º" for p in marcas]
    if not todos:
        nombres_marcas[-1] = "más abajo" if marcas[-1] == tope else nombres_marcas[-1]
        if marcas[-1] != tope:
            marcas.append(tope)
            nombres_marcas.append("más abajo")
    fig.update_layout(
        height=max(300, paso * tope + 80), margin=dict(l=10, r=230, t=20, b=10), separators=",.",
        paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)", hovermode="closest",
        yaxis=dict(autorange="reversed", tickvals=marcas, ticktext=nombres_marcas,
                   showgrid=False, zeroline=False, fixedrange=True),
        xaxis=dict(tickvals=xs, ticktext=etiquetas_x, showgrid=False, zeroline=False,
                   tickangle=0 if len(xs) <= 10 else -45),
    )
    return fig


def punto_clickeado(estado) -> tuple[str, str] | None:
    """El punto clickeado en un `ranking`, como `(tema, período)`, del estado que
    Streamlit guarda para el gráfico (`st.session_state[key]` con `on_select`).
    None si no hay ninguno seleccionado."""
    try:
        puntos = estado["selection"]["points"] if estado else []
    except (KeyError, TypeError):
        return None
    for punto in puntos:
        datos = punto.get("customdata")
        if isinstance(datos, list) and len(datos) > 3:
            return str(datos[3]), str(datos[0])
    return None


def selector_de_resaltados(nombres: list[str], clave_grafico: str, clave_selector: str,
                           cosa: str = "temas") -> tuple[list[str], str]:
    """El selector «Resaltar» de un `ranking`, que también toma los clics: un
    clic en un punto de una línea la resalta, y otro clic en esa línea la saca.
    Va antes del gráfico. Es lo único del componente que usa Streamlit.

    Devuelve los resaltados y la clave para el gráfico, que cambia con cada
    clic: si no, el gráfico recuerda el punto elegido y un segundo clic en él no
    avisa nada, porque para Streamlit la selección no cambió.
    """
    import streamlit as st

    clave_vuelta = f"{clave_grafico}_vuelta"
    vuelta = st.session_state.get(clave_vuelta, 0)
    punto = punto_clickeado(st.session_state.get(f"{clave_grafico}_{vuelta}"))
    actuales = [n for n in (st.session_state.get(clave_selector) or []) if n in nombres]
    if punto is not None:
        vuelta += 1
        st.session_state[clave_vuelta] = vuelta
        if punto[0] in actuales:
            actuales = [n for n in actuales if n != punto[0]]
        elif punto[0] in nombres:
            actuales = actuales + [punto[0]]
    st.session_state[clave_selector] = actuales
    resaltados = st.multiselect(
        "Resaltar", nombres, key=clave_selector, placeholder=f"Elegí {cosa} o hacé clic en un punto del gráfico",
        help="Lo resaltado queda encima, más grueso y con su color; el resto, en gris. Un clic en un "
             "punto del gráfico resalta su línea, y otro clic en esa línea la saca. La × de cada una también la "
             "saca, y la × de la derecha las saca todas.",
    )
    return resaltados, f"{clave_grafico}_{vuelta}"
