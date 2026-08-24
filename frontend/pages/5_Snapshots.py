"""
Página: Snapshots.

Un snapshot fija un corte reproducible del corpus: todos los mensajes hasta un
`id_m` dado. Reemplaza a la vieja base congelada — en vez de duplicar 12 millones
de filas en otra base, se guarda el límite y las corridas filtran por él.

El corte es por **orden de inserción**, no por fecha del mensaje: un scrape puede
traer mensajes viejos y entran igual con id alto. El rango de fechas, cuando hace
falta, va aparte en los parámetros de la corrida.
"""

import os
import sys

import streamlit as st

# Asegurar que components/ esté en el path cuando se corre desde pages/
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from components.api import TIMEOUT_LARGO, fetch
from components.sidebar import render_sidebar
from components.ui import CSS_COMUN

st.set_page_config(
    page_title="Snapshots — uy-social",
    page_icon="📸",
    layout="wide",
    initial_sidebar_state="expanded",
)

st.markdown(CSS_COMUN, unsafe_allow_html=True)
render_sidebar()

st.title("📸 Snapshots del corpus")
st.markdown(
    "Fijá un **corte reproducible** del corpus para que dos corridas del modelo "
    "sean comparables entre sí, aunque el scraper siga trayendo mensajes nuevos."
)
st.divider()

# ══════════════════════════════════════════════════════════════════════════════
# CREAR
# ══════════════════════════════════════════════════════════════════════════════
with st.expander("➕ Fijar un snapshot nuevo", expanded=False):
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
        crear = st.form_submit_button("📸 Fijar snapshot", use_container_width=True)

        if crear:
            if not name_ss:
                st.error("El nombre es obligatorio.")
            else:
                with st.spinner("Contando el corpus..."):
                    # Timeout largo: el COUNT sobre 12,5M de mensajes tarda unos
                    # 15 segundos, muy por encima del default pensado para los
                    # paneles que refrescan solos.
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
                        f"✅ **{name_ss}** quedó fijado con "
                        f"**{resultado['msg_qtty_ss']:,}** mensajes."
                    )

# ══════════════════════════════════════════════════════════════════════════════
# LISTAR
# ══════════════════════════════════════════════════════════════════════════════
st.subheader("📋 Snapshots registrados")

snapshots, err = fetch("/snapshots")

if err:
    st.error(err)
elif not snapshots:
    st.info(
        "Todavía no hay ningún snapshot. Fijá el primero cuando quieras empezar a "
        "experimentar con un corpus que no se mueva.",
        icon="📭",
    )
else:
    for snap in snapshots:
        descripcion = snap.get("desc_ss") or ""
        st.markdown(
            f"""
            <div class='tarjeta'>
                <h4>{snap['name_ss']}</h4>
                <p>
                    <strong>Mensajes:</strong> {snap['msg_qtty_ss']:,} &nbsp;|&nbsp;
                    <strong>Fijado:</strong> {str(snap.get('date_ss') or '—').replace('T', ' ')}
                </p>
                <p style='margin-top:.5rem'>{descripcion}</p>
            </div>
            """,
            unsafe_allow_html=True,
        )

    st.caption(
        f"{len(snapshots)} snapshot(s). La cantidad de mensajes se calculó al fijarlo "
        "y no se recalcula: si se borraran mensajes por debajo del corte, ese número "
        "quedaría desactualizado."
    )
