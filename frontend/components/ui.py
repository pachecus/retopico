"""Componente compartido: badges de estado, render de logs y toasts tras un rerun.

Se usan en varias páginas, así que se definen una sola vez.
"""

from datetime import datetime
from html import escape

import streamlit as st

# Mismo orden que el ENUM de la base.
ESTADOS = ["READY", "RUNNING", "FINISHED", "INTERRUPTED", "ERROR"]

# ERROR es terminal; INTERRUPTED se rearma solo, pero poder adelantarlo sirve.
ESTADOS_REACTIVABLES = {"ERROR", "INTERRUPTED"}

_COLOR_ESTADO = {
    "READY":       ("#1e3a5f", "#93c5fd"),
    "RUNNING":     ("#78350f", "#fbbf24"),
    "FINISHED":    ("#065f46", "#6ee7b7"),
    "INTERRUPTED": ("#7c2d12", "#fdba74"),
    "ERROR":       ("#7f1d1d", "#fca5a5"),
    # No es un estado de la base: ver ESTADO_EN_CLUSTER en components/cluster.py.
    "EN EL CLUSTER": ("#3b2a5e", "#c4b5fd"),
}

_COLOR_NIVEL = {
    "INFO":    "#94a3b8",
    "WARNING": "#fbbf24",
    "ERROR":   "#fca5a5",
}

CSS_COMUN = """
<style>
.stApp { background-color: #0f172a; }
h1, h2, h3 { color: #f1f5f9 !important; }
p, label, span { color: #cbd5e1; }

.tarjeta {
    background:#1e293b;
    border:1px solid #334155;
    border-radius:12px;
    padding:1.2rem 1.5rem;
    margin-bottom:.8rem;
}
.tarjeta h4 { color:#60a5fa; margin:0 0 .4rem; }
/* El ID que usan los archivos y comandos del cluster. */
.tarjeta h4 .id-tarea { color:#94a3b8; font-weight:500; margin-right:.4rem; }
.tarjeta p  { color:#94a3b8; font-size:.85rem; margin:0; }

.log {
    background:#0b1220;
    border:1px solid #1e293b;
    border-radius:8px;
    padding:.9rem 1.1rem;
    font-family: ui-monospace, "Cascadia Code", "Consolas", monospace;
    font-size:.8rem;
    line-height:1.75;
    max-height:420px;
    overflow-y:auto;
    overflow-x:auto;
}
.log-linea { white-space:pre; }
.log-ts    { color:#475569; }
.log-event { color:#e2e8f0; font-weight:600; }
.log-campo { color:#64748b; }

div[data-testid="stButton"] > button {
    background: linear-gradient(135deg,#3b82f6,#2563eb);
    color:white; border:none; border-radius:8px; font-weight:600;
}
div[data-testid="stButton"] > button:hover {
    background: linear-gradient(135deg,#2563eb,#1d4ed8);
}
</style>
"""


def guardar_toast(texto: str, icon: str | None = None) -> None:
    """Deja un toast para la próxima corrida. Es para llamarla antes de `st.rerun`:
    un `st.toast` directo no se llega a ver, porque el rerun lo descarta."""
    st.session_state["_toast_guardado"] = (texto, icon)


def mostrar_toast_guardado() -> None:
    """Muestra el toast que dejó `guardar_toast`. Va al principio de cada página que
    la use, antes de los botones que pueden volver a reiniciar la corrida."""
    guardado = st.session_state.pop("_toast_guardado", None)
    if guardado:
        texto, icon = guardado
        st.toast(texto, icon=icon)


def badge_estado(estado: str | None) -> str:
    """HTML de la píldora de estado. Devuelve un guión si no hay estado."""
    if not estado:
        return "<span style='color:#64748b'>—</span>"
    fondo, texto = _COLOR_ESTADO.get(estado, ("#334155", "#cbd5e1"))
    return (
        f"<span style='background:{fondo};color:{texto};padding:2px 10px;"
        f"border-radius:20px;font-size:.78rem;font-weight:600;'>{estado}</span>"
    )


def formatear_corrida(nombre: str) -> str:
    """`schedule_1_20260824_030000` → `24/08/2026 03:00:00`.

    Si no matchea el formato de `lib/joblog` se devuelve tal cual.
    """
    partes = nombre.rsplit("_", 2)
    if len(partes) == 3:
        try:
            momento = datetime.strptime(f"{partes[1]}_{partes[2]}", "%Y%m%d_%H%M%S")
            return momento.strftime("%d/%m/%Y %H:%M:%S")
        except ValueError:
            pass
    return nombre


def render_log(lineas: list[dict], vacio: str = "Todavía no hay líneas.") -> None:
    """Pinta las líneas de un log JSONL."""
    if not lineas:
        st.caption(vacio)
        return

    filas = []
    for linea in lineas:
        ts = str(linea.get("ts", ""))[11:23]  # la fecha ya está en el nombre del archivo
        nivel = linea.get("level", "INFO")
        evento = linea.get("event", "")
        color = _COLOR_NIVEL.get(nivel, "#94a3b8")

        extras = " ".join(
            f"{k}={v}"
            for k, v in linea.items()
            if k not in ("ts", "level", "event")
        )
        # `extras` arrastra texto del corpus: el scraper loguea el título del
        # hilo y el nombre del foro.
        filas.append(
            f"<div class='log-linea'>"
            f"<span class='log-ts'>{escape(ts)}</span> "
            f"<span style='color:{color};font-weight:600'>{escape(nivel):<7}</span> "
            f"<span class='log-event'>{escape(evento)}</span> "
            f"<span class='log-campo'>{escape(extras)}</span>"
            f"</div>"
        )

    st.markdown(f"<div class='log'>{''.join(filas)}</div>", unsafe_allow_html=True)
