"""
Gráficos de la pestaña de Evolución
===================================
Funciones que reciben el reporte de `POST /evolucion/analizar` (ver
`lib/topic_evolution/reporte.py`) y devuelven figuras de Plotly o tablas. No
usan Streamlit, así se pueden probar solas.

Una «ventana» es un run sobre un período (las ventanas de una serie pueden
superponerse), un «hilo» es un tema seguido a lo largo de las ventanas, y
«clasificados» son los mensajes de una ventana que cayeron en un tema (sin contar
«sin tópico» ni los tópicos que son puro ruido).

El volumen de un hilo es `unicos`, sus mensajes distintos: con ventanas
superpuestas la suma de sus mensajes por ventana contaría dos veces los que caen
en dos ventanas.

Los colores son los del tema (`components/colores.py`), con el significado que
tienen en el resto de la app: violeta lo que se vincula por parecido (los hilos),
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


def volumen(hilo: dict[str, Any]) -> int:
    """Mensajes distintos del hilo, cada uno contado una vez."""
    return hilo.get("unicos") or sum(hilo["mensajes"])


def ordenar_hilos(hilos: list[dict[str, Any]], orden: str) -> list[dict[str, Any]]:
    """Los hilos en el orden pedido (ver `ORDENES`)."""
    if orden == "inicio":
        return sorted(hilos, key=lambda h: (h["primera"], -volumen(h)))
    if orden == "duracion":
        return sorted(hilos, key=lambda h: (-(h.get("dias") or h["largo"]), -volumen(h)))
    return sorted(hilos, key=lambda h: -volumen(h))


def mapa_de_hilos(reporte: dict[str, Any], orden: str = "volumen", cantidad: int = 25,
                  en_porcentaje: bool = True) -> go.Figure | None:
    """El mapa de calor: una fila por hilo, una columna por ventana. Se lee de un
    vistazo cuándo aparece un tema, cuándo crece y cuándo se apaga."""
    if not reporte["hilos"]:
        return None
    # Los `cantidad` de mayor volumen, y recién después se ordenan como se pidió:
    # si no, «por inicio» mostraría los más viejos aunque sean diminutos.
    elegidos = sorted(reporte["hilos"], key=lambda h: -volumen(h))[:cantidad]
    hilos = ordenar_hilos(elegidos, orden)
    columnas = etiquetas_de_ventanas(reporte)
    base = clasificados(reporte)

    z, texto = [], []
    for hilo in hilos:
        fila, fila_texto = [], []
        for w, n in enumerate(hilo["mensajes"]):
            valor = (100 * n / base[w] if base[w] else 0.0) if en_porcentaje else n
            fila.append(valor)
            palabras = ", ".join(hilo["palabras"].get(str(w), [])[:5])
            fila_texto.append(
                f"<b>{hilo['etiqueta']}</b><br>{columnas[w]}<br>{_miles(n)} mensajes"
                + (f" ({100 * n / base[w]:.1f}% de la ventana)" if base[w] else "")
                + (f"<br><i>{palabras}</i>" if palabras else "")
            )
        z.append(fila)
        texto.append(fila_texto)

    fig = go.Figure(go.Heatmap(
        z=z, x=columnas, y=[f"#{h['id']} {h['etiqueta']}" for h in hilos], text=texto,
        hovertemplate="%{text}<extra></extra>",
        colorscale=_escala(), xgap=2, ygap=2,
        colorbar=dict(title="% de la<br>ventana" if en_porcentaje else "mensajes"),
    ))
    fig.update_yaxes(autorange="reversed")
    return _layout(fig, alto=max(360, 24 * len(hilos) + 90))


def figura_de_hilo(reporte: dict[str, Any], hilo: dict[str, Any]) -> go.Figure:
    """Un hilo: los mensajes por ventana (barras) y qué parte de lo clasificado de
    la ventana son (línea). La línea separa «el tema crece» de «la ventana tuvo más
    mensajes»."""
    columnas = etiquetas_de_ventanas(reporte)
    base = clasificados(reporte)
    porcentaje = [100 * n / b if b else 0.0 for n, b in zip(hilo["mensajes"], base)]
    fig = go.Figure()
    fig.add_bar(x=columnas, y=hilo["mensajes"], name="Mensajes", marker_color=_color("blue"),
                hovertemplate="%{y:,} mensajes<extra></extra>")
    fig.add_scatter(x=columnas, y=porcentaje, name="% de la ventana", yaxis="y2", mode="lines+markers",
                    line=dict(color=_color("orange"), width=2), hovertemplate="%{y:.1f}% de la ventana<extra></extra>")
    fig.update_layout(yaxis=dict(title="Mensajes"),
                      yaxis2=dict(title="% de lo clasificado", overlaying="y", side="right", showgrid=False))
    return _layout(fig, alto=340)


def tabla_de_hilo(reporte: dict[str, Any], hilo: dict[str, Any]) -> pd.DataFrame:
    """Qué había en el hilo en cada ventana: sus palabras y los tópicos que lo
    forman (más de uno cuando el tema se dividió o se fusionó)."""
    filas = []
    for w, etiqueta in enumerate(etiquetas_de_ventanas(reporte)):
        topicos = hilo["topicos"].get(str(w), [])
        filas.append({
            "Ventana": etiqueta,
            "Mensajes": hilo["mensajes"][w],
            "Tópicos": len(topicos),
            "Palabras": ", ".join(hilo["palabras"].get(str(w), [])) or "—",
        })
    return pd.DataFrame(filas)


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
    return _layout(fig, alto=380)


def hilo_por_fuente(reporte: dict[str, Any], hilo: dict[str, Any], nivel: str = "redes",
                    maximo: int = 8) -> go.Figure | None:
    """Un hilo repartido por red social (`nivel="redes"`) o por foro (`"foros"`):
    de dónde sale cada tema y si eso cambia con el tiempo. Los `maximo` mayores y
    el resto junto."""
    fuentes: dict[str, list[int]] = hilo[nivel]
    if not fuentes:
        return None
    ordenadas = sorted(fuentes, key=lambda k: -sum(fuentes[k]))
    principales = ordenadas[:maximo]
    series = {k: [float(n) for n in fuentes[k]] for k in principales}
    resto = [float(sum(fuentes[k][w] for k in ordenadas[maximo:])) for w in range(len(hilo["mensajes"]))]
    return _apilado(etiquetas_de_ventanas(reporte), series, resto, "Mensajes", "Otros")


def fuentes_disponibles(reporte: dict[str, Any], nivel: str = "foros") -> list[str]:
    """Las redes o los foros, de más a menos mensajes en toda la serie."""
    totales = reporte["totales"][nivel]
    return sorted(totales, key=lambda k: -sum(totales[k]))


def fuente_por_hilo(reporte: dict[str, Any], clave: str, nivel: str = "foros", maximo: int = 8,
                    en_porcentaje: bool = True) -> go.Figure | None:
    """Un foro (o una red) repartido por hilo: qué temas dominan ahí y cómo cambian.
    Lo que no es de los `maximo` hilos dibujados (otros hilos, temas de una sola
    ventana, «sin tópico», ruido) queda junto como «Resto»."""
    total = reporte["totales"][nivel].get(clave)
    if not total:
        return None
    n = len(total)
    hilos = [h for h in reporte["hilos"] if h[nivel].get(clave)]
    hilos.sort(key=lambda h: -sum(h[nivel][clave]))
    principales = hilos[:maximo]
    factor = [100 / t if (en_porcentaje and t) else 1.0 for t in total]
    series = {f"#{h['id']} {h['etiqueta']}": [h[nivel][clave][w] * factor[w] for w in range(n)] for h in principales}
    # Lo dibujado son sólo los principales: el resto es todo lo demás del foro,
    # incluidos los hilos que no entraron entre los `maximo`.
    usado = [sum(h[nivel][clave][w] for h in principales) for w in range(n)]
    resto = [(total[w] - usado[w]) * factor[w] for w in range(n)]
    return _apilado(
        etiquetas_de_ventanas(reporte), series, resto,
        "% de los mensajes del foro" if en_porcentaje else "Mensajes",
        "Resto (otros hilos, temas de una ventana, sin tópico)",
    )


def flujo(reporte: dict[str, Any], por_ventana: int = 8) -> go.Figure | None:
    """El diagrama de flujo entre ventanas: los `por_ventana` tópicos más grandes
    de cada una y los vínculos entre ellos. El ancho de un vínculo es el tamaño
    del más chico de los dos tópicos."""
    ventanas = reporte["ventanas"]
    elegidos: dict[tuple[int, int], int] = {}
    etiquetas, hover = [], []
    for w, ventana in enumerate(ventanas):
        temas = [t for t in ventana["topicos"] if not t["es_outlier"] and not t["sin_contenido"]]
        for t in sorted(temas, key=lambda t: -t["mensajes"])[:por_ventana]:
            elegidos[(w, t["posicion"])] = len(etiquetas)
            etiquetas.append(f"{etiqueta_corta(ventana)} · {t['etiqueta']}")
            hover.append(f"{t['etiqueta']}<br>{_miles(t['mensajes'])} mensajes")
    origen, destino, valor, texto = [], [], [], []
    tamanio = {(w, t["posicion"]): t["mensajes"] for w, v in enumerate(ventanas) for t in v["topicos"]}
    for v in reporte["vinculos"]:
        a, b = tuple(v["desde"]), tuple(v["hasta"])
        if a in elegidos and b in elegidos:
            origen.append(elegidos[a])
            destino.append(elegidos[b])
            valor.append(max(1, min(tamanio[a], tamanio[b])))
            texto.append(f"parecido {v['score']:.2f}" + (f" · salta {v['salto']} ventana(s)" if v["salto"] else ""))
    if not valor:
        return None
    # Los tópicos en celeste (son datos) y los vínculos en violeta (parecido). Al
    # pasar el mouse, el vínculo se enciende, como en el Sankey de Tópicos.
    violeta = _color("violet")
    fig = go.Figure(go.Sankey(
        arrangement="snap",
        node=dict(label=etiquetas, color=_color("blue"), customdata=hover, pad=14, thickness=16,
                  hovertemplate="%{customdata}<extra></extra>", line=dict(width=0)),
        link=dict(source=origen, target=destino, value=valor, customdata=texto,
                  hovertemplate="%{source.label} → %{target.label}<br>%{customdata}<extra></extra>",
                  color=_rgba(violeta, 0.3), hovercolor=_rgba(violeta, 0.85)),
        # Sin el halo de Plotly en las etiquetas: sobre el tema claro las desenfoca.
        textfont=dict(shadow="none"),
    ))
    # El alto lo manda la columna con más nodos: unos 45 px por tópico para que las
    # etiquetas no se pisen.
    fig.update_layout(height=max(520, 45 * por_ventana), font_size=12, separators=",.",
                      margin=dict(l=10, r=10, t=10, b=10), paper_bgcolor="rgba(0,0,0,0)")
    return fig


TIPOS_DE_EVENTO = {
    "nace": "Nace (aparece un tema nuevo)",
    "muere": "Muere (desaparece)",
    "se_divide": "Se divide en varios",
    "se_fusiona": "Se fusiona con otros",
}


def tabla_de_eventos(reporte: dict[str, Any], tipo: str, ventana: int | None = None,
                     minimo: int = 30) -> pd.DataFrame:
    """Los eventos de un tipo, de más a menos mensajes. `con` son los tópicos con
    los que se divide o se fusiona."""
    etiquetas = etiquetas_de_ventanas(reporte)
    filas = []
    for e in reporte["eventos"]:
        if e["tipo"] != tipo or e["mensajes"] < minimo or (ventana is not None and e["ventana"] != ventana):
            continue
        fila = {"Ventana": etiquetas[e["ventana"]], "Tema": e["etiqueta"], "Mensajes": e["mensajes"]}
        if tipo in ("se_divide", "se_fusiona"):
            fila["Con"] = " | ".join(f"{etiquetas[c['ventana']]}: {c['etiqueta']}" for c in e["con"])
        filas.append(fila)
    columnas = ["Ventana", "Tema", "Mensajes"] + (["Con"] if tipo in ("se_divide", "se_fusiona") else [])
    return pd.DataFrame(filas, columns=columnas).sort_values("Mensajes", ascending=False, ignore_index=True)


def nacimientos_y_muertes(reporte: dict[str, Any], minimo: int = 30) -> go.Figure:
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
    """Qué hay en cada ventana: lo que está en los hilos mostrados, los otros temas,
    lo que es puro ruido y lo que quedó sin tópico."""
    columnas = etiquetas_de_ventanas(reporte)
    en_hilos = [sum(h["mensajes"][w] for h in reporte["hilos"]) for w in range(len(columnas))]
    base = clasificados(reporte)
    otros = [max(0, b - h) for b, h in zip(base, en_hilos)]
    fig = go.Figure()
    for nombre, valores, color in (
        ("En hilos persistentes", en_hilos, _color("violet")),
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
    "hilos_de_2_o_mas": ("Hilos persistentes", "{:,}"),
    "dias_medio": ("Duración media de un hilo (días)", "{:.1f}"),
    "dias_mediano": ("Duración mediana (días)", "{:.1f}"),
    "dias_maximo": ("Duración máxima (días)", "{:.0f}"),
    "tasa_nace": ("Temas que nacen", "{:.0%}"),
    "tasa_muere": ("Temas que mueren", "{:.0%}"),
    "proporcion_en_hilos_persistentes": ("Mensajes en hilos persistentes", "{:.0%}"),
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
