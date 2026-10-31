"""Componente compartido: badges de estado, tarjetas con número, render de
logs y las animaciones de toda la app.

Se usan igual en varias páginas, así que se definen una sola vez.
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

# Los niveles del log, en los colores del tema (.streamlit/config.toml).
_COLOR_NIVEL = {
    "INFO":    "#9A948A",
    "WARNING": "#E0A458",
    "ERROR":   "#E58B7F",
}

CSS_COMUN = """
<style>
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

/* El log, en el grafito del tema: un poco más oscuro que el fondo. */
.log {
    background:#161514;
    border:1px solid #3A3733;
    border-radius:2px;
    padding:.9rem 1.1rem;
    font-family: ui-monospace, "Cascadia Code", "Consolas", monospace;
    font-size:.8rem;
    line-height:1.75;
    max-height:420px;
    overflow-y:auto;
    overflow-x:auto;
}
.log-linea { white-space:pre; }
.log-ts    { color:#6E6A61; }
.log-event { color:#E9E5DD; font-weight:600; }
.log-campo { color:#8A8478; }
</style>
"""


def badge_estado(estado: str | None) -> str:
    """HTML de la píldora de estado. Devuelve un guión si no hay estado."""
    if not estado:
        return "<span style='color:#64748b'>—</span>"
    fondo, texto = _COLOR_ESTADO.get(estado, ("#334155", "#cbd5e1"))
    return (
        f"<span style='background:{fondo};color:{texto};padding:2px 10px;"
        f"border-radius:20px;font-size:.78rem;font-weight:600;'>{estado}</span>"
    )


# Movimiento, sólo donde dice algo:
# - las tarjetas del resumen entran escalonadas y se levantan al pasar el mouse;
# - las de la receta ("Cómo se hizo") aparecen en orden, 1 → 4, y una línea las
#   va uniendo: el camino de los mensajes a los tópicos;
# - el estado RUNNING late mientras la evaluación corre, y la badge de una
#   evaluación recién terminada da un salto y suelta un anillo que se expande y
#   se desvanece: verde si terminó, rojo si falló. (Un destello de fondo se
#   confundía con el fondo verde que ya tiene "terminada".)
# - en el Dashboard: la tarjeta de "Ahora" cuyo número cambió vuelve a entrar,
#   el punto de "en vivo" late, y los avisos entran de a uno;
# - en Tareas: la tarea que acaba de terminar o fallar marca su badge como las
#   evaluaciones de Tópicos, y el conteo de "Encolar" salta cuando cambia.
# Cuelga de las `key=` propias (`.st-key-*`), no de clases internas de
# Streamlit. Con "reducir movimiento" no se anima nada.
MOVIMIENTO_CSS = """
<style>
@keyframes aparecer { from { opacity: 0; transform: translateY(6px); } to { opacity: 1; transform: none; } }
@keyframes latir { 0%, 100% { opacity: 1; } 50% { opacity: .45; } }
@keyframes trazo { from { transform: scaleX(0); } to { transform: scaleX(1); } }
@keyframes salto { 0% { transform: scale(1); } 30% { transform: scale(1.18); } 55% { transform: scale(.96); } 100% { transform: scale(1); } }
@keyframes anillo-ok { 0% { box-shadow: 0 0 0 0 rgba(157, 203, 140, .7); } 100% { box-shadow: 0 0 0 10px rgba(157, 203, 140, 0); } }
@keyframes anillo-error { 0% { box-shadow: 0 0 0 0 rgba(229, 139, 127, .7); } 100% { box-shadow: 0 0 0 10px rgba(229, 139, 127, 0); } }

[class*="st-key-tarjeta_"] {
    animation: aparecer .4s ease-out both;
    transition: transform .15s ease-out, border-color .15s ease-out;
}
[class*="st-key-tarjeta_"]:hover {
    transform: translateY(-2px);
    border-color: color-mix(in srgb, currentColor 35%, transparent);
}
.st-key-tarjeta_1 { animation-delay: .05s; }
.st-key-tarjeta_2 { animation-delay: .10s; }
.st-key-tarjeta_3 { animation-delay: .15s; }
.st-key-tarjeta_4 { animation-delay: .20s; }
.st-key-tarjeta_5 { animation-delay: .25s; }

/* La receta: una tarjeta por paso, y entre cada par una línea que se dibuja
   cuando aparece la siguiente. */
.st-key-tarjeta_receta_0 { animation-delay: 0s; }
.st-key-tarjeta_receta_1 { animation-delay: .3s; }
.st-key-tarjeta_receta_2 { animation-delay: .6s; }
.st-key-tarjeta_receta_3 { animation-delay: .9s; }
[class*="st-key-tarjeta_receta_"] { position: relative; overflow: visible; }
.st-key-tarjeta_receta_0::after, .st-key-tarjeta_receta_1::after, .st-key-tarjeta_receta_2::after {
    content: ""; position: absolute; top: 50%; right: -1.05rem; width: 1rem; height: 2px;
    background: #E0A458; opacity: .7; transform-origin: left;
    animation: trazo .3s ease-out both;
}
.st-key-tarjeta_receta_0::after { animation-delay: .2s; }
.st-key-tarjeta_receta_1::after { animation-delay: .5s; }
.st-key-tarjeta_receta_2::after { animation-delay: .8s; }

/* Las tarjetas de "Ahora" (Dashboard) llevan su valor en la key: cuando el
   número cambia, la tarjeta es nueva y vuelve a entrar. Sin cambios, nada se
   mueve. */
[class*="st-key-tarjeta_ahora_1_"] { animation-delay: .05s; }
[class*="st-key-tarjeta_ahora_2_"] { animation-delay: .10s; }
[class*="st-key-tarjeta_ahora_3_"] { animation-delay: .15s; }
[class*="st-key-tarjeta_ahora_4_"] { animation-delay: .20s; }

/* "En vivo": el punto junto al estado de la API late mientras el panel se
   refresca solo. */
@keyframes vivo { 0%, 100% { opacity: 1; transform: scale(1); } 50% { opacity: .35; transform: scale(.8); } }
.rt-vivo { display: inline-block; width: 8px; height: 8px; border-radius: 50%;
           background: #8DB580; animation: vivo 2s ease-in-out infinite; }

/* Los avisos entran de a uno, deslizándose; "nada pendiente", con un salto. */
@keyframes deslizar { from { opacity: 0; transform: translateX(-12px); } to { opacity: 1; transform: none; } }
[class*="st-key-aviso_"] { animation: deslizar .35s ease-out both; }
.st-key-aviso_1 { animation-delay: .08s; }
.st-key-aviso_2 { animation-delay: .16s; }
.st-key-aviso_3 { animation-delay: .24s; }
.st-key-aviso_4 { animation-delay: .32s; }
.st-key-aviso_5 { animation-delay: .40s; }
.st-key-nada_pendiente { animation: salto .5s ease-out .2s both; }

/* La curva del corpus (Snapshots) se dibuja de izquierda a derecha al entrar. */
@keyframes revelar { from { clip-path: inset(0 100% 0 0); } to { clip-path: inset(0 0 0 0); } }
.st-key-crecimiento { animation: revelar 1.1s cubic-bezier(.3, .7, .2, 1) .1s both; }

/* El conteo de mensajes de "Encolar" (Tareas) lleva el número en la key: al
   cambiar un filtro, la badge es nueva y entra con un salto. */
[class*="st-key-conteo_v"] { animation: salto .45s ease-out both; transform-origin: left center; }

[class*="st-key-estado_"][class*="_RUNNING"] { animation: latir 1.6s ease-in-out infinite; }
[class*="st-key-estado_"][class*="_recien"] { border-radius: 6px; }
/* Con retardo: la badge aparece mientras la página todavía dibuja gráficos y
   tablas, y una animación que corre en ese momento se traba a la mitad. */
[class*="st-key-estado_"][class*="_FINISHED_recien"] { animation: salto .5s ease-out 1.5s both, anillo-ok 1s ease-out 1.6s 3; }
[class*="st-key-estado_"][class*="_ERROR_recien"] { animation: salto .5s ease-out 1.5s both, anillo-error 1s ease-out 1.6s 3; }

@media (prefers-reduced-motion: reduce) {
    [class*="st-key-tarjeta_"], [class*="st-key-tarjeta_"]::after, [class*="st-key-estado_"],
    [class*="st-key-aviso_"], .st-key-nada_pendiente, .rt-vivo, [class*="st-key-conteo_v"],
    .st-key-crecimiento, [class*="st-key-flecha"] {
        animation: none !important; transition: none !important;
    }
}
</style>
"""


# El diagrama de flujo (`flujo()`: Pipelines y Prompts): los pasos entran en
# orden, y después una luz lo recorre, encendiendo cada tarjeta un instante y
# empujando la flecha que sigue. La luz es ámbar, o violeta en un flujo
# violeta (`--luz`). Cada paso necesita su retardo, así que las reglas se
# generan (`tarjeta_paso<i>_` y `flecha<i>_`, con el índice primero para que
# `paso1_` no coincida con `paso11_`).
FLUJO_PASOS_MAX = 20
_FLUJO_CSS = """
@keyframes encender {
    0%, 100% { box-shadow: none; }
    35% { border-color: var(--luz, #E0A458);
          box-shadow: 0 0 0 1px var(--luz, #E0A458), 0 0 18px var(--luz-halo, rgba(224, 164, 88, .45)); }
}
[class*="st-key-flujo_violet_"] { --luz: #A994C4; --luz-halo: rgba(169, 148, 196, .45); }
@keyframes asomar { from { opacity: 0; transform: translateX(-6px); } to { opacity: 1; transform: none; } }
@keyframes empuje { 0%, 100% { transform: none; } 45% { transform: translateX(5px) scale(1.25); } }
""" + "".join(
    f'[class*="st-key-tarjeta_paso{i}_"] {{ animation: aparecer .35s ease-out {i * .12:.2f}s both, '
    f'encender .8s ease-out {.6 + i * .22:.2f}s; }}\n'
    f'[class*="st-key-flecha{i}_"] {{ animation: asomar .3s ease-out {i * .12 + .08:.2f}s both, '
    f'empuje .5s ease-out {.75 + i * .22:.2f}s; }}\n'
    for i in range(FLUJO_PASOS_MAX)
)
MOVIMIENTO_CSS = MOVIMIENTO_CSS.replace("@media (prefers-reduced-motion", _FLUJO_CSS + "@media (prefers-reduced-motion", 1)


# El racimo del logo como señal de "trabajando": arriba a la derecha, aparece
# sólo si el script lleva más de medio segundo corriendo (el refresco de las
# evaluaciones cada 5 s es más corto y no lo dispara), y los tres puntos giran
# uno alrededor del otro. Lee el estado de `.stApp[data-test-script-state]`,
# un atributo de Streamlit: si cambia de nombre, el racimo simplemente no sale.
CARGANDO_HTML = """
<style>
/* El logo más grande que el máximo de st.logo (28 px de alto), para que se
   lea y se vea su animación. Cuelga del data-testid del logo. */
[data-testid="stSidebarLogo"] { height: 3.4rem !important; max-width: 100%; }
[data-testid="stSidebarHeader"] { height: auto !important; padding-top: 1.2rem; }
.rt-cargando { position: fixed; top: 1.05rem; right: 4.2rem; z-index: 999990; width: 26px; height: 26px;
               opacity: 0; pointer-events: none; transition: opacity .2s ease-out 0s; }
.stApp[data-test-script-state="running"] .rt-cargando { opacity: 1; transition-delay: .5s; }
.rt-cargando svg { width: 100%; height: 100%; animation: rt-girar 1.4s linear infinite; }
.rt-cargando circle { fill: #7FB5E0; }
@keyframes rt-girar { to { transform: rotate(360deg); } }
@media (prefers-reduced-motion: reduce) { .rt-cargando svg { animation: none; } }
</style>
<div class="rt-cargando" role="status" aria-label="Cargando">
  <svg viewBox="0 0 26 26" aria-hidden="true">
    <circle cx="13" cy="7.5" r="4"/>
    <circle cx="18.5" cy="17" r="2.9" opacity=".75"/>
    <circle cx="7.5" cy="17" r="2.2" opacity=".5"/>
  </svg>
</div>
"""


# El estado como lo lee una persona, y el color de su badge.
ESTADO_LEGIBLE = {
    "READY":       ("en cola", "blue"),
    "RUNNING":     ("corriendo", "orange"),
    "FINISHED":    ("terminada", "green"),
    "INTERRUPTED": ("interrumpida", "orange"),
    "ERROR":       ("error", "red"),
    # No es un estado de la base: ver ESTADO_EN_CLUSTER en components/cluster.py.
    "EN EL CLUSTER": ("en el cluster", "violet"),
}


def flujo(pasos: list[dict], lugar: str, color: str = "orange") -> None:
    """Un diagrama de pasos unidos por flechas, que se acomodan en varias líneas
    si no entran en una. Entran en orden y una luz del color los recorre (ver
    _FLUJO_CSS). Cada paso es un dict con `numero` y `nombre`, y opcionales
    `detalle` (abajo, en gris) y `ayuda` (tooltip). `lugar` distingue las keys:
    las pestañas se dibujan todas en la misma corrida y no pueden repetirlas."""
    with st.container(horizontal=True, gap="small", vertical_alignment="center",
                      key=f"flujo_{color}_{lugar}"):
        for i, paso in enumerate(pasos):
            with st.container(border=True, width="content", key=f"tarjeta_paso{i}_{lugar}"):
                texto = f":{color}-badge[{paso['numero']}] **{paso['nombre']}**"
                if paso.get("detalle"):
                    texto += f"  \n:gray[{paso['detalle']}]"
                st.markdown(texto, help=paso.get("ayuda"))
            if i < len(pasos) - 1:
                st.container(key=f"flecha{i}_{lugar}", width="content").markdown(
                    f":{color}[:material/arrow_forward:]")


def badge_md(estado: str | None) -> str:
    """Badge nativo de Markdown para el estado, sin HTML: toma los colores del tema."""
    if not estado:
        return ":gray-badge[sin calcular]"
    texto, color = ESTADO_LEGIBLE.get(estado, (estado.lower(), "gray"))
    return f":{color}-badge[{texto}]"


def metric_card(key: str, color: str, icon: str, label: str, value, help: str | None = None) -> None:
    """Un número en su tarjeta, con el ícono de color de lo que cuenta. La `key`
    tiene que empezar con `tarjeta_`: así entra y se levanta como todas (ver
    MOVIMIENTO_CSS). Si lleva el valor, la tarjeta vuelve a entrar cuando cambia."""
    with st.container(border=True, height="stretch", key=key):
        st.markdown(f":{color}[:material/{icon}:] {label}", help=help)
        st.metric(label, value, label_visibility="collapsed")


def value_text(value) -> str:
    """Un valor de parámetro para leer: sí/no, listas separadas por coma."""
    if isinstance(value, bool):
        return "sí" if value else "no"
    if isinstance(value, list):
        return ", ".join(str(v) for v in value)
    return str(value)


def param_chips(params: dict | None, schema: dict | None = None,
                 skip: frozenset[str] = frozenset(), color: str | None = None):
    """Cada parámetro en su ficha: el nombre en gris y el valor resaltado (en
    `color`, el de la sección). Con el esquema del modelo (`params_mdl`), el
    nombre es su título legible y la descripción va en el tooltip. Lo usan
    "Cómo se hizo" en Tópicos y las instancias en Modelos."""
    items = [(k, v) for k, v in (params or {}).items() if k not in skip]
    if not items:
        st.caption("Sin parámetros.")
        return
    props = (schema or {}).get("properties", {})
    with st.container(horizontal=True, gap="small"):
        for key, value in items:
            meta = props.get(key, {})
            label = meta.get("title") or key.replace("_", " ")
            with st.container(border=True, width="content", gap=None):
                text = f"**{value_text(value)}**"
                st.markdown(f":gray[{label}]  \n" + (f":{color}[{text}]" if color else text),
                            help=meta.get("description"))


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
