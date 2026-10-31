"""
Página: Snapshots. Un corte reproducible del corpus: los mensajes hasta un `id_m`
dado, en vez de duplicar el corpus en otra base.

Corta por orden de inserción, no por fecha del mensaje.
"""

import os
import sys

import plotly.graph_objects as go
import streamlit as st

# Asegurar que components/ esté en el path cuando se corre desde pages/
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from components.api import TIMEOUT_LARGO, fetch
from components.colores import CHART_COLORS
from components.sidebar import render_sidebar

st.set_page_config(
    page_title="Snapshots · ReTópico",
    page_icon="static/retopico_icono.svg",
    layout="wide",
    initial_sidebar_state="expanded",
)

render_sidebar()


def _millones(n: int) -> str:
    """`1972547` → `1,97 M`."""
    return f"{n / 1e6:.2f} M".replace(".", ",")


def crecimiento(snaps: list[dict]) -> go.Figure:
    """El corpus a lo largo de los snapshots: como son cortes acumulados, la
    curva sólo sube, y la pendiente entre dos puntos es lo que sumó ese año."""
    ordered = sorted(snaps, key=lambda s: s["msg_qtty_ss"])
    names = [s["name_ss"] for s in ordered]
    totals = [s["msg_qtty_ss"] for s in ordered]
    hover = [
        f"<b>{s['name_ss']}</b><br>{s['msg_qtty_ss']:,} mensajes<br>"
        + (f"+{s['msg_qtty_ss'] - ordered[i - 1]['msg_qtty_ss']:,} desde {ordered[i - 1]['name_ss']}"
           if i else "el primer corte")
        for i, s in enumerate(ordered)
    ]
    celeste = CHART_COLORS[0]
    fig = go.Figure(go.Scatter(
        # Posiciones, no los nombres: un nombre como "2019" Plotly lo toma por número.
        x=list(range(len(names))), y=totals, mode="lines+markers+text",
        line=dict(color=celeste, width=3, shape="spline", smoothing=0.8),
        # El área se desvanece hacia abajo, del celeste al fondo.
        fill="tozeroy",
        fillgradient=dict(type="vertical", colorscale=[[0, "rgba(127,181,224,0)"],
                                                       [1, "rgba(127,181,224,.38)"]]),
        marker=dict(size=12, color=celeste, line=dict(color="#1C1B1A", width=3)),
        text=[f"<b>{_millones(n)}</b>" for n in totals], textposition="top center",
        textfont=dict(color="#E9E5DD", size=12),
        hovertext=hover, hoverinfo="text",
    ))
    fig.update_layout(
        height=300, showlegend=False, margin=dict(l=24, r=24, t=30, b=10),
        paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)",
        # Aire a los costados: si no, el primer y el último punto quedan cortados.
        xaxis=dict(showgrid=False, zeroline=False, showline=False, ticks="",
                   range=[-0.4, len(names) - 0.6], tickvals=list(range(len(names))), ticktext=names,
                   tickfont=dict(color="#9A948A", size=12)),
        yaxis=dict(visible=False, range=[0, max(totals) * 1.18]),
        hoverlabel=dict(bgcolor="#272522", font_color="#E9E5DD"),
    )
    return fig

st.title("Snapshots")
st.caption(
    "Un corte reproducible del corpus, para que dos corridas del modelo sean "
    "comparables entre sí aunque el scraper siga trayendo mensajes nuevos."
)

# ══════════════════════════════════════════════════════════════════════════════
# CREAR
# ══════════════════════════════════════════════════════════════════════════════
with st.expander("Fijar un snapshot nuevo", expanded=False, icon=":material/add_a_photo:"):
    with st.form("form_nuevo_snapshot"):
        name_ss = st.text_input(
            "Nombre",
            placeholder="ej. corpus-2026-08",
            help="Con qué nombre lo vas a elegir después al encolar una corrida.",
        )
        desc_ss = st.text_area(
            "Descripción",
            placeholder="ej. Foto tomada antes de sumar los foros de Reddit.",
            height=80,
        )
        st.caption(
            "El límite y la cantidad de mensajes se resuelven solos, en el momento. "
            "Tarda cerca de **15 segundos**: se cuenta el corpus una única vez para "
            "no tener que barrerlo en cada consulta posterior."
        )
        crear = st.form_submit_button("Fijar snapshot", icon=":material/photo_camera:", type="primary",
                                      width="stretch")

        if crear:
            if not name_ss:
                st.error("El nombre es obligatorio.")
            else:
                with st.spinner("Contando el corpus…", show_time=True):
                    # El COUNT sobre 12,5M de mensajes tarda unos 15 segundos.
                    resultado, err = fetch(
                        "/snapshots",
                        method="POST",
                        payload={"name_ss": name_ss, "desc_ss": desc_ss or None},
                        timeout=TIMEOUT_LARGO,
                    )
                if err:
                    st.error(err)
                else:
                    st.success(
                        f"**{name_ss}** quedó fijado con "
                        f"**{resultado['msg_qtty_ss']:,}** mensajes.",
                        icon=":material/check_circle:",
                    )

# ══════════════════════════════════════════════════════════════════════════════
# LISTAR
# ══════════════════════════════════════════════════════════════════════════════
st.subheader(":blue[:material/inventory_2:] Snapshots registrados")

snapshots, err = fetch("/snapshots")

if err:
    st.error(err)
elif not snapshots:
    st.info(
        "Todavía no hay ningún snapshot. Fijá el primero cuando quieras empezar a "
        "experimentar con un corpus que no se mueva.",
        icon=":material/inbox:",
    )
else:
    # Cuánto sumó cada corte respecto del anterior: son acumulados.
    por_tamano = sorted(snapshots, key=lambda s: s["msg_qtty_ss"])
    anterior = {s["id_ss"]: (por_tamano[i - 1] if i else None) for i, s in enumerate(por_tamano)}

    with st.container(key="crecimiento"):
        st.plotly_chart(crecimiento(snapshots), width="stretch", config={"displayModeBar": False})
    st.caption("Cómo creció el corpus de un corte al siguiente. Pasá el mouse por un punto "
               "para ver cuánto sumó.")
    st.space("small")

    for snap in snapshots:
        # `tarjeta_`: entra y se levanta como las demás (ver MOVIMIENTO_CSS).
        with st.container(border=True, key=f"tarjeta_snap_{snap['id_ss']}"):
            fijado = str(snap.get("date_ss") or "—").replace("T", " ")[:16]
            st.markdown(f"#### :blue[{snap['name_ss']}] :gray[#{snap['id_ss']}]")
            previo = anterior[snap["id_ss"]]
            sumo = (f":orange-badge[:material/trending_up: +{_millones(snap['msg_qtty_ss'] - previo['msg_qtty_ss'])} "
                    f"desde {previo['name_ss']}]" if previo else ":gray-badge[primer corte]")
            st.markdown(f":blue-badge[:material/forum: {snap['msg_qtty_ss']:,} mensajes] {sumo}")
            # Caption y no :gray[]: el ":" de la hora corta la directiva de color.
            st.caption(f"fijado el {fijado}")
            if snap.get("desc_ss"):
                st.caption(snap["desc_ss"])

    st.caption(
        f"{len(snapshots)} snapshot(s). La cantidad de mensajes se calculó al fijarlo "
        "y no se recalcula: si se borraran mensajes por debajo del corte, ese número "
        "quedaría desactualizado."
    )
