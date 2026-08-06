"""
Dashboard mínimo. Consume la API REST del servicio `api`.

Por ahora solo muestra que la cadena completa funciona
(frontend → api → db_manager → base) y los totales del corpus.
"""

import os
import requests
import streamlit as st

API_BASE = os.getenv("API_BASE_URL", "http://api:8404")

st.set_page_config(page_title="uy-social-topic-modeling", page_icon="📊")


def fetch(endpoint: str):
    """GET a la API. Devuelve el JSON, o None mostrando el error en pantalla."""
    try:
        r = requests.get(f"{API_BASE}{endpoint}", timeout=10)
        r.raise_for_status()
        return r.json()
    except requests.exceptions.ConnectionError:
        st.error(f"No se puede conectar a la API en `{API_BASE}`. ¿Está corriendo el servicio?")
    except requests.exceptions.HTTPError as e:
        st.error(f"La API respondió {e.response.status_code} en `{endpoint}`.")
    return None


st.title("📊 uy-social-topic-modeling")
st.caption(f"Datos servidos por `{API_BASE}`")

salud = fetch("/health")
if salud and salud.get("status") == "ok":
    st.success("API y base conectadas")
elif salud:
    st.warning(f"API arriba, pero la base responde: {salud.get('database')}")

st.divider()

resumen = fetch("/resumen")
if resumen:
    col1, col2, col3 = st.columns(3)
    col1.metric("Mensajes", f"{resumen.get('messages', 0):,}")
    col2.metric("Threads", f"{resumen.get('thread', 0):,}")
    col3.metric("Foros", f"{resumen.get('forum', 0):,}")

if st.button("Actualizar"):
    st.rerun()
