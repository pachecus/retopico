"""
Gráficos de la pestaña de Evolución
===================================
Funciones que reciben el reporte de `POST /evolucion/analizar` (ver
`lib/topic_evolution/reporte.py`) y devuelven figuras de Plotly o tablas. No
usan Streamlit, así se pueden probar solas.

Una «ventana» es un run sobre un período (las ventanas de una serie pueden
superponerse), una «corriente» son tópicos conectados a lo largo de las ventanas, y
«clasificados» son los mensajes de una ventana que cayeron en un tema (sin contar
«sin tópico» ni los tópicos que son puro ruido).

El volumen de una corriente es `unicos`, sus mensajes distintos: con ventanas
superpuestas la suma de sus mensajes por ventana contaría dos veces los que caen
en dos ventanas.

Los colores son los del tema (`components/colores.py`), con el significado que
tienen en el resto de la app: violeta lo que se vincula por parecido (las corrientes),
celeste los datos y las palabras, ámbar la asignación de mensajes, verde y rojo lo
que nace y lo que muere, gris lo que no tiene tema. El fondo, las fuentes y la
grilla de cada figura los pone `st.plotly_chart` con el tema de Streamlit.
"""

from __future__ import annotations

from datetime import date
from typing import Any

import pandas as pd
import plotly.graph_objects as go

from components import colores

MESES = ["ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic"]



def _tema() -> str:
    """El tema de la sesión; fuera de Streamlit (en una prueba), el oscuro."""
    try:
        return colores.tema()
    except Exception:
        return "dark"


def _color(nombre: str) -> str:
    """Un color con nombre del tema: blue, orange, green, red, violet, gray, text."""
    return colores._COLOR_TEMA[_tema()][nombre]


def _paleta() -> list[str]:
    """La paleta de categorías del tema."""
    return colores._CHART_COLORS[_tema()]


def _escala() -> list[list]:
    """Celeste, de lo más tenue a lo más fuerte del tema. La celda en 0 (el tema no
    está en esa ventana) es transparente: se ve el fondo."""
    pasos = colores._CHART_SEQUENTIAL[_tema()]
    return [[0, "rgba(0,0,0,0)"]] + [[max(0.001, i / (len(pasos) - 1)), c] for i, c in enumerate(pasos)]


def _texto_sobre(fraccion: float) -> str:
    """Negro o blanco, el que se lea mejor sobre el tono de `_escala` en esa fracción."""
    pasos = colores._CHART_SEQUENTIAL[_tema()]
    fondo = pasos[round(fraccion * (len(pasos) - 1))]
    r, g, b = (int(fondo[i:i + 2], 16) / 255 for i in (1, 3, 5))
    return "#111111" if 0.2126 * r + 0.7152 * g + 0.0722 * b > 0.5 else "#FFFFFF"


def _rgba(hex_: str, alfa: float) -> str:
    r, g, b = (int(hex_[i:i + 2], 16) for i in (1, 3, 5))
    return f"rgba({r},{g},{b},{alfa})"


def _miles(n: int | float) -> str:
    """Con punto de miles, como `ui.numero`."""
    return f"{int(n):,}".replace(",", ".")


ORDENES = {
    "volumen": "Por volumen (los más grandes arriba)",
    "inicio": "Por inicio (cuándo aparece)",
    "duracion": "Por duración (los más largos arriba)",
}


def etiqueta_corta(ventana: dict[str, Any]) -> str:
    """«V3 · 16 mar»: el número de la ventana y cuándo empieza."""
    n = ventana["ventana"] + 1
    desde = ventana.get("desde")
    if desde:
        d = date.fromisoformat(desde)
        return f"V{n} · {d.day} {MESES[d.month - 1]}"
    return f"V{n} · run {ventana['id_r']}"


def etiquetas_de_ventanas(reporte: dict[str, Any]) -> list[str]:
    return [etiqueta_corta(v) for v in reporte["ventanas"]]


def clasificados(reporte: dict[str, Any]) -> list[int]:
    """Mensajes de cada ventana que cayeron en un tema."""
    return [v["total"] - v["sin_topico"] - v["sin_contenido"] for v in reporte["ventanas"]]


def _layout(fig: go.Figure, alto: int = 420) -> go.Figure:
    fig.update_layout(
        height=alto, margin=dict(l=10, r=10, t=30, b=10), separators=",.",
        paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)",
        legend=dict(orientation="h", yanchor="bottom", y=1.02, x=0),
    )
    return fig


def volumen(corriente: dict[str, Any]) -> int:
    """Mensajes distintos de la corriente, cada uno contado una vez."""
    return corriente.get("unicos") or sum(corriente["mensajes"])


def ordenar_corrientes(corrientes: list[dict[str, Any]], orden: str) -> list[dict[str, Any]]:
    """Las corrientes en el orden pedido (ver `ORDENES`)."""
    if orden == "inicio":
        return sorted(corrientes, key=lambda h: (h["primera"], -volumen(h)))
    if orden == "duracion":
        return sorted(corrientes, key=lambda h: (-(h.get("dias") or h["largo"]), -volumen(h)))
    return sorted(corrientes, key=lambda h: -volumen(h))


def mapa_de_corrientes(reporte: dict[str, Any], orden: str = "volumen", cantidad: int | None = None,
                  en_porcentaje: bool = True) -> go.Figure | None:
    """El mapa de calor: una fila por corriente, una columna por ventana. Se lee de un
    vistazo cuándo aparece un tema, cuándo crece y cuándo se apaga."""
    if not reporte["corrientes"]:
        return None
    # Los `cantidad` de mayor volumen, y recién después se ordenan como se pidió:
    # si no, «por inicio» mostraría los más viejos aunque sean diminutos.
    elegidos = sorted(reporte["corrientes"], key=lambda h: -volumen(h))[:cantidad]
    corrientes = ordenar_corrientes(elegidos, orden)
    columnas = etiquetas_de_ventanas(reporte)
    base = clasificados(reporte)

    z, texto = [], []
    for corriente in corrientes:
        fila, fila_texto = [], []
        for w, n in enumerate(corriente["mensajes"]):
            valor = (100 * n / base[w] if base[w] else 0.0) if en_porcentaje else n
            fila.append(valor)
            palabras = ", ".join(corriente["palabras"].get(str(w), [])[:5])
            fila_texto.append(
                f"<b>{corriente['etiqueta']}</b><br>{columnas[w]}<br>{_miles(n)} mensajes"
                + (f" ({100 * n / base[w]:.1f}% de la ventana)" if base[w] else "")
                + (f"<br><i>{palabras}</i>" if palabras else "")
            )
        z.append(fila)
        texto.append(fila_texto)

    fig = go.Figure(go.Heatmap(
        z=z, x=columnas, y=[f"#{h['id']} {h['etiqueta']}" for h in corrientes], text=texto,
        hovertemplate="%{text}<extra></extra>",
        colorscale=_escala(), xgap=2, ygap=2,
        colorbar=dict(title="% de la<br>ventana" if en_porcentaje else "mensajes"),
    ))
    fig.update_yaxes(autorange="reversed")
    return _layout(fig, alto=max(360, 24 * len(corrientes) + 90))


def figura_de_corriente(reporte: dict[str, Any], corriente: dict[str, Any]) -> go.Figure:
    """Una corriente: los mensajes por ventana (barras) y qué parte de lo clasificado de
    la ventana son (línea). La línea separa «el tema crece» de «la ventana tuvo más
    mensajes»."""
    columnas = etiquetas_de_ventanas(reporte)
    base = clasificados(reporte)
    porcentaje = [100 * n / b if b else 0.0 for n, b in zip(corriente["mensajes"], base)]
    fig = go.Figure()
    fig.add_bar(x=columnas, y=corriente["mensajes"], name="Mensajes", marker_color=_color("blue"),
                hovertemplate="%{y:,} mensajes<extra></extra>")
    fig.add_scatter(x=columnas, y=porcentaje, name="% de la ventana", yaxis="y2", mode="lines+markers",
                    line=dict(color=_color("orange"), width=2), hovertemplate="%{y:.1f}% de la ventana<extra></extra>")
    fig.update_layout(yaxis=dict(title="Mensajes"),
                      yaxis2=dict(title="% de lo clasificado", overlaying="y", side="right", showgrid=False))
    return _layout(fig, alto=340)


def tabla_de_corriente(reporte: dict[str, Any], corriente: dict[str, Any]) -> pd.DataFrame:
    """Qué había en la corriente en cada ventana: sus palabras y los tópicos que la
    forman (más de uno cuando el tema se dividió o se fusionó)."""
    filas = []
    for w, etiqueta in enumerate(etiquetas_de_ventanas(reporte)):
        topicos = corriente["topicos"].get(str(w), [])
        filas.append({
            "Ventana": etiqueta,
            "Mensajes": corriente["mensajes"][w],
            "Tópicos": len(topicos),
            "Palabras": ", ".join(corriente["palabras"].get(str(w), [])) or "—",
        })
    return pd.DataFrame(filas)


# Hasta cuántas series la leyenda de un gráfico apilado va arriba del gráfico.
LEYENDA_ARRIBA = 12


def _apilado(columnas: list[str], series: dict[str, list[float]], restante: list[float] | None,
             titulo_y: str, nombre_restante: str) -> go.Figure:
    fig = go.Figure()
    paleta = _paleta()
    for k, (nombre, valores) in enumerate(series.items()):
        fig.add_bar(x=columnas, y=valores, name=nombre, marker_color=paleta[k % len(paleta)],
                    hovertemplate=f"{nombre}<br>%{{y:,.1f}}<extra></extra>")
    if restante is not None and any(v > 0 for v in restante):
        fig.add_bar(x=columnas, y=restante, name=nombre_restante, marker_color=_rgba(_color("gray"), 0.45),
                    hovertemplate=f"{nombre_restante}<br>%{{y:,.1f}}<extra></extra>")
    fig.update_layout(barmode="stack", yaxis_title=titulo_y)
    _layout(fig, alto=380 if len(series) <= LEYENDA_ARRIBA else 560)
    # Muchas series no entran arriba sin tapar el gráfico: a la derecha, la leyenda se desplaza.
    if len(series) > LEYENDA_ARRIBA:
        fig.update_layout(legend=dict(orientation="v", yanchor="top", y=1, x=1.01))
    return fig


def corriente_por_fuente(reporte: dict[str, Any], corriente: dict[str, Any], nivel: str = "redes",
                    maximo: int | None = None) -> go.Figure | None:
    """Una corriente repartida por red social (`nivel="redes"`) o por foro (`"foros"`):
    de dónde sale cada tema y si eso cambia con el tiempo. Todas, o las `maximo`
    mayores y el resto junto."""
    fuentes: dict[str, list[int]] = corriente[nivel]
    if not fuentes:
        return None
    ordenadas = sorted(fuentes, key=lambda k: -sum(fuentes[k]))
    principales = ordenadas[:maximo]
    series = {k: [float(n) for n in fuentes[k]] for k in principales}
    otras = ordenadas[len(principales):]
    resto = [float(sum(fuentes[k][w] for k in otras)) for w in range(len(corriente["mensajes"]))]
    return _apilado(etiquetas_de_ventanas(reporte), series, resto, "Mensajes", "Otros")


def fuentes_disponibles(reporte: dict[str, Any], nivel: str = "foros") -> list[str]:
    """Las redes o los foros, de más a menos mensajes en toda la serie."""
    totales = reporte["totales"][nivel]
    return sorted(totales, key=lambda k: -sum(totales[k]))


def corrientes_de_fuente(reporte: dict[str, Any], clave: str, nivel: str = "foros") -> list[dict[str, Any]]:
    """Las corrientes con mensajes en un foro (o una red), de más a menos mensajes ahí."""
    corrientes = [h for h in reporte["corrientes"] if h[nivel].get(clave)]
    return sorted(corrientes, key=lambda h: -sum(h[nivel][clave]))


def fuente_por_corriente(reporte: dict[str, Any], clave: str, nivel: str = "foros", maximo: int | None = None,
                    en_porcentaje: bool = True) -> go.Figure | None:
    """Un foro (o una red) repartido por corriente: qué temas dominan ahí y cómo cambian.
    Dibuja todas las corrientes, o las `maximo` con más mensajes ahí. Lo demás (temas de
    una sola ventana, «sin tópico», ruido y las corrientes que no se dibujan) queda junto
    como «Resto»."""
    total = reporte["totales"][nivel].get(clave)
    if not total:
        return None
    n = len(total)
    corrientes = corrientes_de_fuente(reporte, clave, nivel)
    principales = corrientes[:maximo]
    factor = [100 / t if (en_porcentaje and t) else 1.0 for t in total]
    series = {f"#{h['id']} {h['etiqueta']}": [h[nivel][clave][w] * factor[w] for w in range(n)] for h in principales}
    # El resto es todo lo demás del foro, incluidas las corrientes que no se dibujan.
    usado = [sum(h[nivel][clave][w] for h in principales) for w in range(n)]
    resto = [(total[w] - usado[w]) * factor[w] for w in range(n)]
    return _apilado(
        etiquetas_de_ventanas(reporte), series, resto,
        "% de los mensajes del foro" if en_porcentaje else "Mensajes",
        "Resto (otras corrientes, temas de una ventana, sin tópico)" if len(principales) < len(corrientes)
        else "Resto (temas de una ventana, sin tópico)",
    )


def temas_de_ventana(ventana: dict[str, Any]) -> list[dict[str, Any]]:
    """Los tópicos de una ventana que se pueden vincular, de más a menos mensajes."""
    temas = [t for t in ventana["topicos"] if not t["es_outlier"] and not t["sin_contenido"]]
    return sorted(temas, key=lambda t: -t["mensajes"])


def flujo(reporte: dict[str, Any], por_ventana: int | None = None) -> go.Figure | None:
    """El diagrama de flujo entre ventanas: una columna por ventana, con los tópicos que
    tengan algún vínculo dibujable: todos, o solo entre los `por_ventana` más grandes de
    cada una. El ancho de un vínculo es el tamaño del más chico de los dos tópicos.

    La columna se le indica a Plotly: si no, ubica cada tópico según sus conexiones y
    uno sin vínculos hacia atrás cae en la primera columna, sea de la ventana que sea."""
    ventanas = reporte["ventanas"]
    n = len(ventanas)
    candidatos: dict[tuple[int, int], dict[str, Any]] = {}
    for w, ventana in enumerate(ventanas):
        for t in temas_de_ventana(ventana)[:por_ventana]:
            candidatos[(w, t["posicion"])] = t
    vinculos = [v for v in reporte["vinculos"]
                if tuple(v["desde"]) in candidatos and tuple(v["hasta"]) in candidatos]
    if not vinculos:
        return None

    predecesores: dict[tuple[int, int], list[tuple[int, int]]] = {}
    conectados: set[tuple[int, int]] = set()
    for v in vinculos:
        a, b = tuple(v["desde"]), tuple(v["hasta"])
        conectados |= {a, b}
        predecesores.setdefault(b, []).append(a)

    # Cada tópico cerca de sus predecesores, para que se crucen menos líneas.
    altura: dict[tuple[int, int], float] = {}
    columnas = [[c for c in candidatos if c[0] == w and c in conectados] for w in range(n)]
    for columna in columnas:
        def orden(c: tuple[int, int]) -> tuple[float, int]:
            previas = [altura[p] for p in predecesores.get(c, [])]
            return (sum(previas) / len(previas) if previas else 1.0, -candidatos[c]["mensajes"])

        for i, c in enumerate(sorted(columna, key=orden)):
            altura[c] = (i + 0.5) / len(columna)

    etiquetas = etiquetas_de_ventanas(reporte)
    nodos = [c for columna in columnas for c in columna]
    # Las etiquetas van a la derecha del tópico, salvo en la última columna, que van a
    # la izquierda: ese último tramo es el doble de ancho para que entren las dos.
    x_de = [w / n for w in range(n - 1)] + [1.0]
    largo_etiqueta = max(22, 180 // n)

    def corta(texto_tema: str) -> str:
        return texto_tema if len(texto_tema) <= largo_etiqueta else texto_tema[:largo_etiqueta - 1] + "…"

    indice = {c: i for i, c in enumerate(nodos)}
    violeta, gris = _color("violet"), _color("gray")
    origen, destino, valor, texto, color, color_hover = [], [], [], [], [], []
    for v in vinculos:
        a, b = tuple(v["desde"]), tuple(v["hasta"])
        origen.append(indice[a])
        destino.append(indice[b])
        valor.append(max(1, min(candidatos[a]["mensajes"], candidatos[b]["mensajes"])))
        texto.append(f"{etiquetas[a[0]]} → {etiquetas[b[0]]}<br>parecido {v['score']:.2f}".replace(".", ",")
                     + (f"<br>saltea {v['salto']} ventana(s)" if v["salto"] else ""))
        # Los que saltean en gris: un Sankey no tiene líneas punteadas.
        base = gris if v["salto"] else violeta
        color.append(_rgba(base, 0.3))
        color_hover.append(_rgba(base, 0.85))
    # Los tópicos en celeste (son datos) y los vínculos en violeta (parecido). Al
    # pasar el mouse, el vínculo se enciende, como en el Sankey de Tópicos.
    fig = go.Figure(go.Sankey(
        arrangement="snap",
        node=dict(label=[corta(candidatos[c]["etiqueta"]) for c in nodos], color=_color("blue"),
                  x=[min(0.999, max(0.001, x_de[c[0]])) for c in nodos], y=[altura[c] for c in nodos],
                  customdata=[f"{etiquetas[c[0]]}<br>{candidatos[c]['etiqueta']}<br>"
                              f"{_miles(candidatos[c]['mensajes'])} mensajes" for c in nodos],
                  pad=14, thickness=16, hovertemplate="%{customdata}<extra></extra>", line=dict(width=0)),
        link=dict(source=origen, target=destino, value=valor, customdata=texto,
                  hovertemplate="%{source.label} → %{target.label}<br>%{customdata}<extra></extra>",
                  color=color, hovercolor=color_hover),
        # Sin el halo de Plotly en las etiquetas: sobre el tema claro las desenfoca.
        textfont=dict(shadow="none"),
    ))
    for w, etiqueta in enumerate(etiquetas):
        fig.add_annotation(x=x_de[w], y=1.0, xref="paper", yref="paper", yanchor="bottom", showarrow=False,
                           xanchor="left" if w == 0 else ("right" if w == n - 1 else "center"),
                           text=f"<b>{etiqueta}</b>", font=dict(size=12))
    # El alto lo manda la columna con más nodos: unos 45 px por tópico para que las
    # etiquetas no se pisen.
    fig.update_layout(height=max(520, 45 * max(len(c) for c in columnas)), font_size=12, separators=",.",
                      margin=dict(l=10, r=10, t=34, b=10), paper_bgcolor="rgba(0,0,0,0)")
    return fig


TIPOS_DE_EVENTO = {
    "nace": "Nace (aparece un tema nuevo)",
    "muere": "Muere (desaparece)",
    "se_divide": "Un tema se abre en varios",
    "se_fusiona": "Varios temas se juntan en uno",
}
# Cómo se llama cada tipo en las filas del mapa de eventos.
FILAS_DE_EVENTO = {"nace": "Nacen", "muere": "Mueren", "se_divide": "Se abren", "se_fusiona": "Se juntan"}
# Cómo se llama, en la tabla, la columna con los temas relacionados con el evento.
COLUMNA_RELACIONADOS = {"se_divide": "Pasa a", "se_fusiona": "Viene de"}


def tipos_de_evento(reporte: dict[str, Any]) -> dict[str, str]:
    """Los tipos de evento que pueden pasar en este análisis: con el mejor par mutuo,
    cada tópico tiene un vínculo como mucho hacia cada lado y nada se abre ni se junta."""
    if reporte["config"]["modo_corrientes"] == "mutuas":
        return {t: TIPOS_DE_EVENTO[t] for t in ("nace", "muere")}
    return TIPOS_DE_EVENTO


def eventos_de(reporte: dict[str, Any], tipo: str, ventana: int | None = None,
               minimo: int = 0) -> list[dict[str, Any]]:
    """Los eventos de un tipo, de más a menos mensajes. `minimo` mira el tema del
    evento, no los relacionados con él."""
    return sorted(
        (e for e in reporte["eventos"] if e["tipo"] == tipo and e["mensajes"] >= minimo
         and (ventana is None or e["ventana"] == ventana)),
        key=lambda e: -e["mensajes"],
    )


def tabla_de_eventos(reporte: dict[str, Any], tipo: str, eventos: list[dict[str, Any]]) -> pd.DataFrame:
    """Una fila por evento de `eventos_de`, en el mismo orden. En las divisiones y
    las fusiones, una columna más con los temas relacionados y sus mensajes."""
    etiquetas = etiquetas_de_ventanas(reporte)
    relacionados = COLUMNA_RELACIONADOS.get(tipo)
    filas = []
    for e in eventos:
        fila = {"Ventana": etiquetas[e["ventana"]], "Tema": e["etiqueta"], "Mensajes": e["mensajes"]}
        if relacionados:
            fila[relacionados] = " | ".join(
                f"{etiquetas[c['ventana']]}: {c['etiqueta']} ({_miles(c['mensajes'])})"
                for c in sorted(e["con"], key=lambda c: -c["mensajes"])
            )
            saltea = max(abs(c["ventana"] - e["ventana"]) - 1 for c in e["con"])
            fila["Saltea"] = f"{saltea} ventana(s)" if saltea else "—"
        filas.append(fila)
    columnas = ["Ventana", "Tema", "Mensajes"] + ([relacionados, "Saltea"] if relacionados else [])
    return pd.DataFrame(filas, columns=columnas)


def _evento_posible(tipo: str, ventana: int, cantidad: int) -> bool:
    """La primera ventana no tiene anteriores con las que comparar, y la última no
    tiene siguientes: ahí no se puede saber si un tema nace o muere, por ejemplo."""
    if tipo in ("nace", "se_fusiona"):
        return ventana > 0
    return ventana < cantidad - 1


def mapa_de_eventos(reporte: dict[str, Any], minimo: int = 0,
                    seleccion: tuple[str, int] | None = None) -> go.Figure:
    """Cuántos temas (de al menos `minimo` mensajes) tienen cada tipo de evento posible en
    este análisis (`tipos_de_evento`) en cada ventana, con el número escrito. `seleccion` es la celda `(tipo, ventana)`
    que va marcada.

    Las celdas de un mapa de calor no se pueden elegir con un clic en Plotly: encima
    va un punto invisible por celda, que es lo que recibe el hover y el clic.
    """
    columnas = etiquetas_de_ventanas(reporte)
    tipos = list(tipos_de_evento(reporte))
    conteo = {(t, w): 0 for t in tipos for w in range(len(columnas))}
    for e in reporte["eventos"]:
        if e["mensajes"] >= minimo and (e["tipo"], e["ventana"]) in conteo:
            conteo[e["tipo"], e["ventana"]] += 1

    posible = {c: _evento_posible(c[0], c[1], len(columnas)) for c in conteo}
    z = [[conteo[t, w] if posible[t, w] else None for w in range(len(columnas))] for t in tipos]
    tope = max(1, *conteo.values())
    fig = go.Figure()
    fig.add_heatmap(
        z=z, x=list(range(len(columnas))), y=list(range(len(tipos))), colorscale=_escala(), zmin=0, zmax=tope,
        hoverinfo="skip", xgap=2, ygap=2, showscale=False,
    )

    celdas = list(conteo)
    invisible = dict(marker=dict(opacity=0))
    fig.add_scatter(
        x=[w for _, w in celdas], y=[tipos.index(t) for t, _ in celdas], mode="markers",
        marker=dict(symbol="square", size=30, opacity=0), selected=invisible, unselected=invisible,
        customdata=[[t, w, posible[t, w]] for t, w in celdas],
        text=[f"<b>{FILAS_DE_EVENTO[t]}</b> · {columnas[w]}<br>"
              + (f"{_miles(conteo[t, w])} tema(s). Clic para verlos en la tabla." if posible[t, w]
                 else "No se puede saber en esta ventana.")
              for t, w in celdas],
        hovertemplate="%{text}<extra></extra>", showlegend=False,
    )
    # El número va aparte para elegir su color: el de Plotly queda gris sobre los tonos medios.
    for t, w in celdas:
        n = conteo[t, w]
        if not posible[t, w]:
            texto, color = "—", _color("gray")
        else:
            texto, color = _miles(n), _texto_sobre(n / tope) if n else _color("gray")
        fig.add_annotation(x=w, y=tipos.index(t), text=texto, showarrow=False, font=dict(size=13, color=color))
    if seleccion is not None and seleccion in conteo:
        y = tipos.index(seleccion[0])
        fig.add_shape(type="rect", x0=seleccion[1] - 0.5, x1=seleccion[1] + 0.5, y0=y - 0.5, y1=y + 0.5,
                      line=dict(color=_color("text"), width=2))

    fig.update_layout(
        hovermode="closest", hoverdistance=-1, dragmode=False,
        xaxis=dict(tickvals=list(range(len(columnas))), ticktext=columnas, range=[-0.5, len(columnas) - 0.5],
                   showgrid=False, zeroline=False, fixedrange=True, tickangle=0 if len(columnas) <= 10 else -45),
        yaxis=dict(tickvals=list(range(len(tipos))), ticktext=[FILAS_DE_EVENTO[t] for t in tipos],
                   range=[len(tipos) - 0.5, -0.5], showgrid=False, zeroline=False, fixedrange=True),
    )
    return _layout(fig, alto=90 + 50 * len(tipos))


def celda_clickeada(estado) -> tuple[str, int] | None:
    """La celda `(tipo, ventana)` clickeada en `mapa_de_eventos`, del estado que
    Streamlit guarda para el gráfico. None si no hay ninguna o si en esa celda no se
    puede saber."""
    try:
        puntos = estado["selection"]["points"] if estado else []
    except (KeyError, TypeError):
        return None
    for punto in puntos:
        datos = punto.get("customdata")
        if isinstance(datos, list) and len(datos) == 3 and datos[2]:
            return str(datos[0]), int(datos[1])
    return None


def diagrama_de_evento(reporte: dict[str, Any], evento: dict[str, Any]) -> go.Figure:
    """Una división o una fusión: los temas de antes a la izquierda y los de después
    a la derecha. El largo de cada barra son los mensajes del tema en su ventana, con
    la misma escala para todas. Las líneas dicen qué temas se parecen, con su parecido:
    tienen todas el mismo grosor porque no miden mensajes que pasen de uno a otro, y
    van punteadas si saltean alguna ventana."""
    etiquetas = etiquetas_de_ventanas(reporte)
    relacionados = sorted(evento["con"], key=lambda c: -c["mensajes"])
    izquierda, derecha = ([evento], relacionados) if evento["tipo"] == "se_divide" else (relacionados, [evento])
    borde_izq, borde_der, largo_max, grosor = 0.42, 0.58, 0.38, 0.13
    filas = max(len(izquierda), len(derecha))
    mayor = max(max(t["mensajes"] for t in izquierda + derecha), 1)
    azul, violeta = _color("blue"), _color("violet")

    def altura(i: int, cantidad: int) -> float:
        return (filas - cantidad) / 2 + i

    fig = go.Figure()
    for lado, temas in (("izq", izquierda), ("der", derecha)):
        for i, t in enumerate(temas):
            y = altura(i, len(temas))
            largo = max(0.004, largo_max * t["mensajes"] / mayor)
            x0, x1 = (borde_izq - largo, borde_izq) if lado == "izq" else (borde_der, borde_der + largo)
            texto = f"{etiquetas[t['ventana']]} · {t['etiqueta']}<br>{_miles(t['mensajes'])} mensajes"
            fig.add_scatter(
                x=[x0, x1, x1, x0, x0], y=[y - grosor, y - grosor, y + grosor, y + grosor, y - grosor],
                mode="lines", fill="toself", fillcolor=azul, line=dict(width=0), hoveron="fills",
                text=texto, hoverinfo="text", showlegend=False,
            )
            fig.add_annotation(
                x=borde_izq if lado == "izq" else borde_der, y=y - grosor, yanchor="bottom",
                xanchor="right" if lado == "izq" else "left", showarrow=False, font=dict(size=12),
                text=f"{etiquetas[t['ventana']]} · <b>{t['etiqueta']}</b> · {_miles(t['mensajes'])}",
            )

    # La línea sale del único tema de un lado hacia cada uno de los varios del otro.
    pasos = [i / 24 for i in range(25)]
    curva = [p * p * (3 - 2 * p) for p in pasos]
    y_tema = altura(0, 1)
    divide = evento["tipo"] == "se_divide"
    for i, c in enumerate(relacionados):
        y_c = altura(i, len(relacionados))
        y_a, y_b = (y_tema, y_c) if divide else (y_c, y_tema)
        valor = f"{c['parecido']:.2f}".replace(".", ",")
        saltea = abs(c["ventana"] - evento["ventana"]) - 1
        fig.add_scatter(
            x=[borde_izq + (borde_der - borde_izq) * p for p in pasos], y=[y_a + (y_b - y_a) * k for k in curva],
            mode="lines", line=dict(color=violeta, width=2, dash="dash" if saltea else "solid"),
            text=f"Parecido {valor}" + (f"<br>Saltea {saltea} ventana(s)" if saltea else ""), hoverinfo="text",
            showlegend=False,
        )
        # El número, del lado de los varios: ahí las líneas ya se separaron.
        p = 0.78 if divide else 0.22
        k = p * p * (3 - 2 * p)
        fig.add_annotation(x=borde_izq + (borde_der - borde_izq) * p, y=y_a + (y_b - y_a) * k, yshift=9,
                           text=valor, showarrow=False, font=dict(size=11, color=_color("violet")))

    for x, xanchor, texto in ((borde_izq, "right", "Antes"), (borde_der, "left", "Después")):
        fig.add_annotation(x=x, y=-0.62, xanchor=xanchor, showarrow=False, text=f"<b>{texto}</b>",
                           font=dict(color=_color("gray")))
    oculto = dict(visible=False, fixedrange=True)
    fig.update_layout(hovermode="closest", dragmode=False, xaxis=dict(range=[0, 1], **oculto),
                      yaxis=dict(range=[filas - 0.45, -0.85], **oculto))
    return _layout(fig, alto=70 + 72 * filas)


def nacimientos_y_muertes(reporte: dict[str, Any], minimo: int = 0) -> go.Figure:
    """Cuántos temas (de al menos `minimo` mensajes) nacen y mueren en cada ventana.
    La primera ventana no tiene nacimientos y la última no tiene muertes: no hay
    con qué comparar."""
    columnas = etiquetas_de_ventanas(reporte)
    nace, muere = [0] * len(columnas), [0] * len(columnas)
    for e in reporte["eventos"]:
        if e["mensajes"] >= minimo:
            if e["tipo"] == "nace":
                nace[e["ventana"]] += 1
            elif e["tipo"] == "muere":
                muere[e["ventana"]] += 1
    fig = go.Figure()
    fig.add_bar(x=columnas, y=nace, name="Nacen", marker_color=_color("green"))
    fig.add_bar(x=columnas, y=[-m for m in muere], name="Mueren", marker_color=_color("red"),
                customdata=muere, hovertemplate="%{customdata} mueren<extra></extra>")
    fig.update_layout(barmode="relative", yaxis_title="Temas")
    return _layout(fig, alto=320)


def composicion_de_ventanas(reporte: dict[str, Any]) -> go.Figure:
    """Qué hay en cada ventana: lo que está en corrientes persistentes, los otros temas,
    lo que es puro ruido y lo que quedó sin tópico."""
    columnas = etiquetas_de_ventanas(reporte)
    en_corrientes = [sum(h["mensajes"][w] for h in reporte["corrientes"]) for w in range(len(columnas))]
    base = clasificados(reporte)
    otros = [max(0, b - h) for b, h in zip(base, en_corrientes)]
    fig = go.Figure()
    for nombre, valores, color in (
        ("En corrientes persistentes", en_corrientes, _color("violet")),
        ("Otros temas (de una sola ventana)", otros, _color("blue")),
        ("Tópicos de ruido", [v["sin_contenido"] for v in reporte["ventanas"]], _color("red")),
        ("Sin tópico", [v["sin_topico"] for v in reporte["ventanas"]], _rgba(_color("gray"), 0.45)),
    ):
        fig.add_bar(x=columnas, y=valores, name=nombre, marker_color=color,
                    hovertemplate=f"{nombre}<br>%{{y:,}} mensajes<extra></extra>")
    fig.update_layout(barmode="stack", yaxis_title="Mensajes")
    return _layout(fig, alto=380)


def tabla_de_ventanas(reporte: dict[str, Any]) -> pd.DataFrame:
    filas = []
    for v in reporte["ventanas"]:
        temas = [t for t in v["topicos"] if not t["es_outlier"] and not t["sin_contenido"]]
        filas.append({
            "Ventana": etiqueta_corta(v),
            "Run": v["id_r"],
            "Período": f"{v['desde']} a {v['hasta']}" if v.get("desde") and v.get("hasta") else "—",
            "Mensajes": v["total"],
            "Temas": len(temas),
            "Ruido": sum(1 for t in v["topicos"] if t["sin_contenido"]),
            "% sin tópico": round(100 * v["sin_topico"] / v["total"], 1) if v["total"] else 0.0,
            "Instancia": v.get("instancia") or "—",
        })
    return pd.DataFrame(filas)


# ── Superposición ────────────────────────────────────────────────────────────

FILAS_DE_COMPARACION = {
    "corrientes_de_2_o_mas": ("Corrientes persistentes", "{:,}"),
    "dias_medio": ("Duración media de una corriente (días)", "{:.1f}"),
    "dias_mediano": ("Duración mediana (días)", "{:.1f}"),
    "dias_maximo": ("Duración máxima (días)", "{:.0f}"),
    "tasa_nace": ("Temas que nacen", "{:.0%}"),
    "tasa_muere": ("Temas que mueren", "{:.0%}"),
    "proporcion_en_corrientes_persistentes": ("Mensajes en corrientes persistentes", "{:.0%}"),
    "ventanas": ("Ventanas", "{:,}"),
    "topicos": ("Temas", "{:,}"),
}


def _formato(valor: Any, patron: str) -> str:
    if valor is None:
        return "—"
    try:
        # Las cantidades con punto de miles, como `ui.numero`.
        return patron.format(valor).replace(",", ".") if "{:," in patron else patron.format(valor)
    except (TypeError, ValueError):
        return str(valor)


def tabla_de_comparacion(reporte: dict[str, Any]) -> pd.DataFrame | None:
    """La serie completa contra la misma serie sin superposición, lado a lado.
    `None` si las ventanas no se pisan."""
    c = reporte.get("comparacion")
    if not c:
        return None
    etiquetas = etiquetas_de_ventanas(reporte)
    columnas = {"Con superposición": c["completa"]}
    for sub in c["subseries"]:
        columnas[f"Sin: {etiquetas[sub['ventanas'][0]].split(' · ')[0]}, "
                 f"{etiquetas[sub['ventanas'][1]].split(' · ')[0]}…"] = sub["resumen"]
    columnas["Sin superposición (promedio)"] = c["promedio"]
    filas = []
    for clave, (nombre, patron) in FILAS_DE_COMPARACION.items():
        fila = {"": nombre}
        for titulo, valores in columnas.items():
            fila[titulo] = _formato(valores.get(clave), patron)
        filas.append(fila)
    return pd.DataFrame(filas)


MODOS_DE_CORRIENTES = {"conectadas": "Todo lo conectado", "mutuas": "Mejor par mutuo"}
FILAS_DE_MODOS = {
    "vinculos": ("Vínculos que usa", "{:,}"),
    "tasa_nace": ("Temas que nacen", "{:.0%}"),
    "tasa_muere": ("Temas que mueren", "{:.0%}"),
    "se_divide": ("Temas que se abren", "{:,}"),
    "se_fusiona": ("Temas en los que se juntan otros", "{:,}"),
    "corrientes_persistentes": ("Corrientes persistentes", "{:,}"),
    "topicos_en_la_mayor": ("Tópicos en la corriente más grande", "{:,}"),
    "max_topicos_por_ventana": ("Máximo de tópicos de una corriente en una ventana", "{:,}"),
    "proporcion_en_corrientes_persistentes": ("Mensajes en corrientes persistentes", "{:.0%}"),
    "dias_mediano": ("Duración mediana (días)", "{:.1f}"),
    "dias_maximo": ("Duración máxima (días)", "{:.0f}"),
}


def tabla_de_modos(reporte: dict[str, Any]) -> pd.DataFrame:
    """Los números de las corrientes y los eventos con cada forma de armarlas, lado a lado. La
    columna del modo con el que se analizó lo dice en el título."""
    elegido = reporte["config"]["modo_corrientes"]
    filas = []
    for clave, (nombre, patron) in FILAS_DE_MODOS.items():
        fila = {"": nombre}
        for modo, titulo in MODOS_DE_CORRIENTES.items():
            columna = f"{titulo} (la de este análisis)" if modo == elegido else titulo
            fila[columna] = _formato(reporte["comparacion_modos"][modo].get(clave), patron)
        filas.append(fila)
    return pd.DataFrame(filas)


def tabla_de_acuerdos(reporte: dict[str, Any]) -> pd.DataFrame | None:
    """Por cada par de ventanas superpuestas, cuánto aciertan las palabras el par que
    dicen los mensajes. `None` si no hay pares superpuestos."""
    acuerdos = reporte.get("acuerdos") or []
    if not acuerdos:
        return None
    etiquetas = etiquetas_de_ventanas(reporte)
    return pd.DataFrame([
        {
            "Par": f"{etiquetas[a['desde']]} → {etiquetas[a['hasta']]}",
            "Mensajes en común": a["mensajes_compartidos"],
            "Tópicos con par claro": a["evaluados"],
            "Acierta el 1.º": _formato(a["tasa_1"], "{:.0%}"),
            "Entre los 3 primeros": _formato(a["tasa_3"], "{:.0%}"),
        }
        for a in acuerdos
    ])


# ── Vista previa de una serie ────────────────────────────────────────────────

# Las barras de la línea de ventanas se dibujan una tras otra; con muchas
# ventanas, más rápido, para que la última no tarde más de un par de segundos.
_PASO_MAXIMO, _DIBUJO_TOTAL = 0.09, 1.6

_LINEA_CSS = """
<style>
@keyframes rt-ventana { from { transform: scaleX(0); } to { transform: scaleX(1); } }
@keyframes rt-ventana-texto { from { opacity: 0; } to { opacity: 1; } }
.rt-ventanas { font-size: 12px; color: var(--rt-texto); }
.rt-ventanas .pista {
    position: relative; height: 22px; margin: 3px 0;
    /* Una raya por día: así se cuenta cuántos días comparte cada par. */
    background-image: repeating-linear-gradient(to right, var(--rt-borde) 0 1px, transparent 1px 100%);
    background-size: var(--rt-dia) 100%;
}
.rt-ventanas .barra {
    position: absolute; top: 0; bottom: 0; border-radius: 2px;
    background: color-mix(in srgb, var(--rt-celeste) var(--rt-tinta), transparent);
    border-left: 2px solid var(--rt-celeste);
    transform-origin: left; animation: rt-ventana .45s cubic-bezier(.3, .7, .2, 1) both;
    display: flex; align-items: center; padding-left: 6px; white-space: nowrap; overflow: hidden;
}
.rt-ventanas .barra span { animation: rt-ventana-texto .3s ease-out both; animation-delay: inherit; }
.rt-ventanas .barra.chica { background: color-mix(in srgb, var(--rt-ambar) 35%, transparent);
                            border-left-color: var(--rt-ambar); }
.rt-ventanas .eje { display: flex; justify-content: space-between; color: var(--rt-gris); margin-top: 6px; }
@media (prefers-reduced-motion: reduce) {
    .rt-ventanas .barra, .rt-ventanas .barra span { animation: none !important; }
}
</style>
"""


def linea_de_ventanas(ventanas: list[dict[str, Any]], minimo: int = 0) -> str:
    """Las ventanas de una serie sobre el calendario, una barra por ventana que
    se dibuja de izquierda a derecha, una tras otra. Muestra lo que el texto
    explica mal: con 6/3, cada día cae en dos ventanas. La tinta de cada barra es
    la cantidad de mensajes; las que tienen menos de `minimo`, en ámbar.

    Devuelve HTML para `st.html`: `ventanas` es lo que da
    `POST /evolucion/series/vista-previa` (`ventana`, `desde`, `hasta`, `mensajes`)."""
    if not ventanas:
        return ""
    desdes = [date.fromisoformat(v["desde"]) for v in ventanas]
    hastas = [date.fromisoformat(v["hasta"]) for v in ventanas]
    inicio, fin = min(desdes), max(hastas)
    dias = (fin - inicio).days + 1
    maximo = max(v["mensajes"] for v in ventanas) or 1
    paso = min(_PASO_MAXIMO, _DIBUJO_TOTAL / len(ventanas))
    filas = []
    for i, (v, d, h) in enumerate(zip(ventanas, desdes, hastas)):
        izquierda = 100 * (d - inicio).days / dias
        ancho = 100 * ((h - d).days + 1) / dias
        tinta = round(20 + 45 * v["mensajes"] / maximo)
        chica = " chica" if v["mensajes"] < minimo else ""
        titulo = (f"V{v['ventana']} · {d.day} {MESES[d.month - 1]} al {h.day} {MESES[h.month - 1]} · "
                  f"{_miles(v['mensajes'])} mensajes")
        filas.append(
            f'<div class="pista"><div class="barra{chica}" title="{titulo}" '
            f'style="left:{izquierda:.3f}%;width:{ancho:.3f}%;--rt-tinta:{tinta}%;animation-delay:{i * paso:.2f}s">'
            f'<span>V{v["ventana"]} · {_miles(v["mensajes"])}</span></div></div>'
        )
    medio = inicio + (fin - inicio) / 2
    eje = "".join(f"<span>{x.day} {MESES[x.month - 1]}</span>" for x in (inicio, medio, fin))
    return (f'{_LINEA_CSS}<div class="rt-ventanas" style="--rt-dia:calc(100% / {dias})">'
            f'{"".join(filas)}<div class="eje">{eje}</div></div>')
