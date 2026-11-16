"""
Portada de ReTópico: el punto de entrada de la aplicación multi-página.

Cuenta qué es ReTópico de un vistazo: el logo, cuatro números del corpus, los
tópicos de la última corrida evaluada como una constelación y por dónde
empezar. El estado del trabajo (qué corre, qué falla) vive en el Dashboard.

La constelación es un SVG propio y no Plotly: cada burbuja flota por su lado
con CSS, y Plotly redibuja el gráfico entero en cada corrida. El SVG, los
números y su CSS van con `st.markdown(unsafe_allow_html=True)` y no con
`st.html`: el sanitizador de `st.html` saca el `<svg>` y este `<style>`.
"""

import math
import os
import sys
from html import escape

import streamlit as st

# Asegurar que components/ esté en el path
sys.path.insert(0, os.path.dirname(__file__))
from components.api import fetch
from components.colores import TOPIC_COLOR, color_red, tema
from components.sidebar import LOGO_ANIMADO, NAV, logo_por_tema_css, render_sidebar
from components.topic_quality import finished_results, topic_rows
from components.ui import numero

st.set_page_config(
    page_title="ReTópico",
    page_icon="static/retopico_icono.svg",
    layout="wide",
    initial_sidebar_state="expanded",
)

# Los números cambian despacio: con diez minutos de atraso dicen lo mismo, y
# /resumen cuenta millones de filas.
CACHE_SECS = 600
# Con la base recién levantada, la primera cuenta del corpus puede pasar de los
# 10 segundos que `fetch` espera por defecto.
API_TIMEOUT = 60
# Las burbujas de la constelación: más no entran legibles.
MAX_BUBBLES = 36
# Las páginas de "Por dónde empezar", del NAV del sidebar.
START_PAGES = ["pages/Topicos.py", "pages/Tareas.py", "pages/Mensajes.py", "pages/Recoleccion.py"]

render_sidebar()


# ── Datos ─────────────────────────────────────────────────────────────────────
class _ErrorDeAPI(Exception):
    """Para que un error de la API no quede guardado en la caché: las funciones
    cacheadas lo lanzan en vez de devolverlo, y quien las llama lo atrapa. Si no,
    una falla de un momento se seguiría mostrando hasta que venza la caché."""


def _pedir(endpoint: str):
    data, err = fetch(endpoint, timeout=API_TIMEOUT)
    if err:
        raise _ErrorDeAPI(err)
    return data


@st.cache_data(ttl=CACHE_SECS, show_spinner=False)
def _numbers_cached():
    return _pedir("/resumen"), len(_pedir("/social-media") or [])


def load_numbers():
    """(resumen del corpus, cantidad de redes, error)."""
    try:
        return (*_numbers_cached(), None)
    except _ErrorDeAPI as e:
        return None, 0, str(e)


@st.cache_data(ttl=CACHE_SECS, show_spinner=False)
def _latest_flow_cached():
    done = [ev["id_r"] for ev in _pedir("/evaluations")
            if ev["name_em"] == "source_flow" and ev["status_ev"] == "FINISHED"]
    if not done:
        return None
    id_r = max(done)
    results = finished_results(_pedir(f"/runs/{id_r}/evaluations"))
    run = next((r for r in _pedir("/runs") if r["id_r"] == id_r), {})
    flow = results["source_flow"]
    rows = [r for r in topic_rows(results) if not r["is_outlier"]]
    return {
        "id_r": id_r,
        "title": run.get("desc_r") or f"Tarea {id_r}",
        "rows": rows,
        "per_topic": flow.get("per_topic") or {},
        "sources": (flow.get("detail") or {}).get("sources") or {},
    }


def load_latest_flow():
    """Los tópicos de la última corrida con `source_flow` terminada: trae, por
    tópico, sus palabras, cuántos mensajes tiene y cuántos de cada red. Devuelve
    (datos, error)."""
    try:
        return _latest_flow_cached(), None
    except _ErrorDeAPI as e:
        return None, str(e)


# ── La constelación ───────────────────────────────────────────────────────────
def _pack(radii: list[float], gap: float = 5.0, stretch: float = 2.1) -> list[tuple[float, float]]:
    """Ubica los círculos, del más grande al más chico, en el primer punto libre
    de una espiral que se abre más a lo ancho que a lo alto (`stretch`): queda
    una nube apaisada, como la página."""
    placed: list[tuple[float, float, float]] = []
    for r in radii:
        angle = 0.0
        while True:
            dist = 3.0 * angle
            x, y = stretch * dist * math.cos(angle), dist * math.sin(angle)
            if all(math.hypot(x - px, y - py) >= r + pr + gap for px, py, pr in placed):
                placed.append((x, y, r))
                break
            angle += 0.12
    return [(x, y) for x, y, _ in placed]


def constellation_svg(data: dict) -> str:
    per_topic, sources = data["per_topic"], data["sources"]
    rows = sorted(data["rows"], key=lambda r: per_topic.get(r["id_dt"], {}).get("messages") or 0,
                  reverse=True)[:MAX_BUBBLES]
    counts = [per_topic.get(r["id_dt"], {}).get("messages") or 0 for r in rows]
    top = max(counts, default=1) or 1
    # El área va con los mensajes: el radio, con la raíz.
    radii = [max(13.0, 74.0 * math.sqrt(c / top)) for c in counts]
    centers = _pack(radii)

    network_ids = sorted(sources, key=int)
    bubbles, used = [], set()
    for k, (row, count, r, (x, y)) in enumerate(zip(rows, counts, radii, centers)):
        per_source = per_topic.get(row["id_dt"], {}).get("per_source") or {}
        main = max(per_source, key=per_source.get) if per_source else None
        name = sources.get(main, "") if main else ""
        if main in network_ids:
            used.add(main)
            color = color_red(name, network_ids.index(main))
        else:
            color = TOPIC_COLOR
        share = round(100 * per_source[main] / count) if main and count else 0
        words = row.get("words") or []
        messages = numero(count)
        tooltip = (f"T{row['number']} · {', '.join(words[:8])}\n{messages} mensajes"
                   + (f" · {share} % en {name}" if name else ""))
        label = ""
        if r >= 24 and words:
            size = min(19.0, r / 3.1)
            label = f'<text y="{size * .35:.1f}" font-size="{size:.1f}">{escape(words[0])}</text>'
            if r >= 44 and len(words) > 1:
                label = (f'<text y="{-size * .25:.1f}" font-size="{size:.1f}">{escape(words[0])}</text>'
                         f'<text class="rt-segunda" y="{size * .95:.1f}" font-size="{size * .72:.1f}">'
                         f'{escape(words[1])}</text>')
        # Tres capas: la posición (atributo SVG), la flotación y la entrada (CSS).
        # Separadas porque una `transform` de CSS pisa la del atributo. Cada
        # burbuja flota con su propio ritmo y entra en orden de tamaño.
        bubbles.append(
            f'<g transform="translate({x:.1f} {y:.1f})">'
            f'<g class="rt-flota" style="--dur:{7 + (k * 37) % 5}s; --dy:{3 + k % 4}px; '
            f'--dx:{2 + (k * 3) % 4}px; animation-delay:-{(k * 1.3) % 7:.1f}s">'
            f'<g class="rt-brota" style="animation-delay:{k * 45}ms">'
            f'<circle r="{r:.1f}" fill="{color}" stroke="{color}"/>{label}'
            f'<title>{escape(tooltip)}</title></g></g></g>'
        )

    xs = [x for x, _ in centers]
    ys = [y for _, y in centers]
    pad = 8
    min_x = min(x - r for x, r in zip(xs, radii)) - pad
    max_x = max(x + r for x, r in zip(xs, radii)) + pad
    min_y = min(y - r for y, r in zip(ys, radii)) - pad
    max_y = max(y + r for y, r in zip(ys, radii)) + pad

    # Todas las redes de la corrida: las que no son mayoría en ninguna burbuja
    # van apagadas, para que no parezca que faltan.
    legend = "".join(
        f'<span><i style="background:{color_red(sources[i], network_ids.index(i))}"></i>'
        f'{escape(sources[i])}</span>'
        if i in used else
        f'<span class="rt-sin-burbuja" title="Tiene mensajes en esta corrida, pero no es la red '
        f'con más mensajes en ninguno de estos tópicos."><i></i>{escape(sources[i])} · no domina ninguno</span>'
        for i in sorted(network_ids, key=lambda i: i not in used)
    )
    return (
        f'<div class="rt-constelacion"><svg viewBox="{min_x:.0f} {min_y:.0f} {max_x - min_x:.0f} '
        f'{max_y - min_y:.0f}" role="img" aria-label="Los tópicos de la última corrida">'
        + "".join(bubbles) + f'</svg><div class="rt-leyenda">{legend}</div></div>'
    )


# ── Estilos de la portada ─────────────────────────────────────────────────────
# Los números cuentan hacia arriba con un contador de CSS (`@property` hace que
# un entero se pueda animar). Los mensajes van en millones con un decimal: la
# parte entera y el decimal salen del mismo contador. Con "reducir movimiento"
# no se anima nada y los números aparecen ya completos.
PORTADA_CSS = """
<style>
@property --n { syntax: '<integer>'; initial-value: 0; inherits: false; }
@property --e { syntax: '<integer>'; initial-value: 0; inherits: false; }
@property --d { syntax: '<integer>'; initial-value: 0; inherits: false; }
@keyframes contar { from { --n: 0; } to { --n: var(--fin); } }
@keyframes brotar { from { opacity: 0; transform: scale(.2); } }
@keyframes flotar {
    from { transform: translate(0, 0); }
    to { transform: translate(var(--dx), calc(-1 * var(--dy))); }
}
@keyframes subir { from { opacity: 0; transform: translateY(10px); } to { opacity: 1; transform: none; } }

.rt-cifras { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 1rem; }
@media (max-width: 760px) { .rt-cifras { grid-template-columns: repeat(2, minmax(0, 1fr)); } }
.rt-cifra {
    border: 1px solid var(--rt-borde); border-radius: .6rem; padding: 1rem 1.1rem;
    animation: subir .5s ease-out both;
}
.rt-cifra:nth-child(2) { animation-delay: .08s; }
.rt-cifra:nth-child(3) { animation-delay: .16s; }
.rt-cifra:nth-child(4) { animation-delay: .24s; }
.rt-cifra small { font-size: .85rem; }
.rt-numero {
    display: block; font-family: "Fraunces", serif; font-size: 2.6rem; line-height: 1.15;
    color: var(--rt-texto); margin-top: .25rem;
    animation: contar 1.8s cubic-bezier(.2, .8, .2, 1) .3s both;
    counter-reset: n var(--n);
}
.rt-numero::after { content: counter(n); }
.rt-millones {
    --e: calc((var(--n) - 5) / 10);
    --d: calc(var(--n) - var(--e) * 10);
    counter-reset: e var(--e) d var(--d);
}
.rt-millones::after { content: counter(e) "," counter(d) " M"; }

.rt-constelacion svg { width: 100%; height: auto; max-height: 460px; display: block; overflow: visible; }
.rt-flota { animation: flotar var(--dur) ease-in-out infinite alternate; }
.rt-brota { animation: brotar .7s cubic-bezier(.2, .8, .2, 1) both;
            transform-box: fill-box; transform-origin: center; }
.rt-brota circle { fill-opacity: .2; stroke-width: 1.5; transition: fill-opacity .2s, stroke-width .2s; }
.rt-brota:hover circle { fill-opacity: .45; stroke-width: 2.5; }
.rt-brota text { fill: var(--rt-texto); text-anchor: middle; font-family: "IBM Plex Sans", sans-serif;
                 font-weight: 600; pointer-events: none; }
.rt-brota text.rt-segunda { fill: var(--rt-gris); font-weight: 400; }
.rt-leyenda { display: flex; flex-wrap: wrap; gap: .4rem 1.1rem; justify-content: center;
              font-size: .8rem; color: var(--rt-gris); margin-top: .6rem; }
.rt-leyenda i { display: inline-block; width: .6rem; height: .6rem; border-radius: 50%;
                margin-right: .35rem; vertical-align: middle; }
.rt-leyenda .rt-sin-burbuja { opacity: .6; cursor: help; }
.rt-leyenda .rt-sin-burbuja i { border: 1px solid var(--rt-gris); box-sizing: border-box; }

@media (prefers-reduced-motion: reduce) {
    .rt-cifra, .rt-flota, .rt-brota { animation: none !important; }
    .rt-numero { animation: none !important; --n: var(--fin); }
}
</style>
"""
st.markdown(PORTADA_CSS, unsafe_allow_html=True)


# ── Arriba: el logo y la frase ────────────────────────────────────────────────
st.space("medium")
with st.container(horizontal_alignment="center"):
    st.container(key="rt_logo_portada", horizontal_alignment="center").image(LOGO_ANIMADO[tema()], width=440)
    st.markdown(logo_por_tema_css(".st-key-rt_logo_portada img", LOGO_ANIMADO), unsafe_allow_html=True)
    st.markdown("### De qué se habla en las redes uruguayas", text_alignment="center")
    st.caption(
        "ReTópico junta los mensajes de foros, subreddits y canales con participación "
        "uruguaya, los limpia y les busca los temas con varios modelos de tópicos, para "
        "compararlos y ver cuál cuenta mejor la conversación.",
        text_alignment="center", width=640,
    )
st.space("medium")


# ── Cuatro números ────────────────────────────────────────────────────────────
summary, n_networks, err_numbers = load_numbers()
flow, err_flow = load_latest_flow()
if err_numbers:
    st.error(f"No se pudieron leer los números del corpus: {err_numbers}", icon=":material/cloud_off:")
else:
    n_topics = len(flow["rows"]) if flow else 0
    millions = round((summary.get("messages") or 0) / 100_000)
    cards = [
        ("blue", "mensajes", "rt-numero rt-millones", millions,
         f"{numero(summary.get('messages') or 0)} mensajes"),
        ("orange", "redes sociales", "rt-numero", n_networks, f"{n_networks} redes"),
        ("green", "foros, subreddits y canales", "rt-numero", summary.get("forum") or 0,
         f"{summary.get('forum') or 0} foros"),
        ("violet", "tópicos en la última corrida", "rt-numero", n_topics, f"{n_topics} tópicos"),
    ]
    colors = {"blue": "var(--rt-celeste)", "orange": "var(--rt-ambar)", "green": "var(--rt-verde)",
              "violet": "var(--rt-violeta)"}
    st.markdown('<div class="rt-cifras">' + "".join(
        f'<div class="rt-cifra"><small style="color:{colors[color]}">{escape(label)}</small>'
        f'<span class="{css}" style="--fin:{value}" role="img" aria-label="{escape(aria)}"></span></div>'
        for color, label, css, value, aria in cards
    ) + "</div>", unsafe_allow_html=True)


# ── La constelación ───────────────────────────────────────────────────────────
st.space("medium")
st.subheader(":violet[:material/bubble_chart:] De qué se está hablando")
if err_flow:
    st.error(f"No se pudieron leer los tópicos: {err_flow}", icon=":material/cloud_off:")
elif not flow or not flow["rows"]:
    st.info("Todavía no hay una corrida con la evaluación source_flow terminada: cuando la "
            "haya, sus tópicos aparecen acá.", icon=":material/hourglass_empty:")
else:
    shown = min(len(flow["rows"]), MAX_BUBBLES)
    st.caption(
        f"Los {shown} tópicos con más mensajes de la última corrida evaluada, "
        f"**{flow['title']}** (#{flow['id_r']}). El tamaño es la cantidad de mensajes y el "
        "color, la red donde más aparece. Pasá el mouse por una burbuja para ver sus palabras."
    )
    st.markdown(constellation_svg(flow), unsafe_allow_html=True)
    st.page_link("pages/Topicos.py", label="Ver esta corrida en Tópicos", icon=":material/arrow_forward:")


# ── Por dónde empezar ─────────────────────────────────────────────────────────
st.space("medium")
st.subheader(":orange[:material/explore:] Por dónde empezar")
pages = {page: (label, icon, desc) for _, items in NAV for page, label, icon, desc in items}
for i, (col, page) in enumerate(zip(st.columns(len(START_PAGES)), START_PAGES)):
    label, icon, desc = pages[page]
    # `tarjeta_`: entra y se levanta como las demás (ver MOVIMIENTO_CSS).
    with col.container(border=True, height="stretch", key=f"tarjeta_{i + 1}"):
        st.markdown(f":orange[:material/{icon}:] **{label}**")
        st.caption(desc)
        st.page_link(page, label=f"Ir a {label}", icon=":material/arrow_forward:")
