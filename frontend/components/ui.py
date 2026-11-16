"""Componente compartido: badges de estado, tarjetas con número, fichas de
parámetros, el diagrama de flujo, el render de logs, los toasts que sobreviven
a un rerun, y los colores y las animaciones de toda la app (`MOVIMIENTO_CSS`,
que emite el sidebar).

Se usan igual en varias páginas, así que se definen una sola vez.
"""

import re
from datetime import datetime
from html import escape

import streamlit as st

# Mismo orden que el ENUM de la base.
ESTADOS = ["READY", "RUNNING", "FINISHED", "INTERRUPTED", "ERROR"]

# ERROR es terminal; INTERRUPTED se rearma solo, pero poder adelantarlo sirve.
ESTADOS_REACTIVABLES = {"ERROR", "INTERRUPTED"}

# Los niveles del log, en las variables del tema (ver MOVIMIENTO_CSS).
_COLOR_NIVEL = {
    "INFO":    "var(--rt-gris)",
    "WARNING": "var(--rt-ambar)",
    "ERROR":   "var(--rt-rojo)",
}

# El estilo del log: lo trae render_log en el mismo bloque, así ninguna página
# tiene que acordarse de inyectarlo.
_LOG_CSS = """<style>
/* El log, un poco más hundido que el fondo. */
.log {
    background:var(--rt-hundido);
    border:1px solid var(--rt-borde);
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
.log-ts    { color:var(--rt-tenue); }
.log-event { color:var(--rt-texto); font-weight:600; }
.log-campo { color:var(--rt-gris); }
</style>"""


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
/* Los colores de lo que no pinta Streamlit (animaciones, el log, la portada),
   para los dos temas: `light-dark()` elige según el `color-scheme` que
   Streamlit le pone a .stApp, así que cambian al instante con el tema. Son
   los de .streamlit/config.toml. */
.stApp {
    --rt-texto: light-dark(#23201D, #E9E5DD);
    --rt-gris: light-dark(#7A7368, #9A948A);
    --rt-tenue: light-dark(#A39B8F, #6E6A61);
    --rt-borde: light-dark(#D8D0C4, #3A3733);
    --rt-hundido: light-dark(#EFEAE2, #161514);
    --rt-celeste: light-dark(#3B7DB5, #7FB5E0);
    --rt-ambar: light-dark(#B86A1E, #E0A458);
    --rt-verde: light-dark(#4F8A3F, #8DB580);
    --rt-rojo: light-dark(#B5483A, #E58B7F);
    --rt-violeta: light-dark(#7558A6, #A994C4);
}

@keyframes aparecer { from { opacity: 0; transform: translateY(6px); } to { opacity: 1; transform: none; } }
@keyframes latir { 0%, 100% { opacity: 1; } 50% { opacity: .45; } }
@keyframes trazo { from { transform: scaleX(0); } to { transform: scaleX(1); } }
@keyframes salto { 0% { transform: scale(1); } 30% { transform: scale(1.18); } 55% { transform: scale(.96); } 100% { transform: scale(1); } }
@keyframes anillo-ok { 0% { box-shadow: 0 0 0 0 color-mix(in srgb, var(--rt-verde) 70%, transparent); }
                       100% { box-shadow: 0 0 0 10px transparent; } }
@keyframes anillo-error { 0% { box-shadow: 0 0 0 0 color-mix(in srgb, var(--rt-rojo) 70%, transparent); }
                          100% { box-shadow: 0 0 0 10px transparent; } }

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
    background: var(--rt-ambar); opacity: .7; transform-origin: left;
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
           background: var(--rt-verde); animation: vivo 2s ease-in-out infinite; }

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
    35% { border-color: var(--luz, var(--rt-ambar));
          box-shadow: 0 0 0 1px var(--luz, var(--rt-ambar)),
                      0 0 18px color-mix(in srgb, var(--luz, var(--rt-ambar)) 45%, transparent); }
}
[class*="st-key-flujo_violet_"] { --luz: var(--rt-violeta); }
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
[data-testid="stSidebarLogo"], [data-testid="stHeaderLogo"] { height: 3.4rem !important; max-width: 100%; }
/* Con la barra cerrada, "RT" en el mismo lugar que el logo con la barra abierta. */
[data-testid="stHeaderLogo"] { margin: 1.2rem 0 0 1rem; }
[data-testid="stSidebarHeader"] { height: auto !important; padding-top: 1.2rem; }
.rt-cargando { position: fixed; top: 1.05rem; right: 4.2rem; z-index: 999990; width: 26px; height: 26px;
               opacity: 0; pointer-events: none; transition: opacity .2s ease-out 0s; }
.stApp[data-test-script-state="running"] .rt-cargando { opacity: 1; transition-delay: .5s; }
.rt-cargando svg { width: 100%; height: 100%; animation: rt-girar 1.4s linear infinite; }
.rt-cargando circle { fill: var(--rt-celeste); }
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


def badge_md(estado: str | None) -> str:
    """Badge nativo de Markdown para el estado, sin HTML: toma los colores del tema."""
    if not estado:
        return ":gray-badge[sin calcular]"
    texto, color = ESTADO_LEGIBLE.get(estado, (estado.lower(), "gray"))
    return f":{color}-badge[{texto}]"


def numero(n: int | float) -> str:
    """Una cantidad con punto de miles, como se escribe en castellano:
    `14832748` → `14.832.748`. Para cantidades; las métricas (0.563) siguen
    con su punto decimal."""
    return f"{n:,}".replace(",", ".")


# Lo que marca `resaltar`: ámbar del tema, tenue, sin cambiar el color del texto.
_MARCA = ('<mark style="background: color-mix(in srgb, var(--rt-ambar) 35%, transparent); '
          'color: inherit; padding: 0 2px; border-radius: 3px;">')


def resaltar(texto: str, palabras: list[str]) -> tuple[str, list[str]]:
    """El `texto` en HTML escapado, con cada una de `palabras` marcada donde
    aparece como palabra entera (o frase entera, si tiene espacios), sin
    distinguir mayúsculas. Devuelve el HTML y las `palabras` que aparecieron,
    en su orden.

    Pensado para el texto preprocesado de un mensaje y las palabras clave de su
    tópico, que salen del mismo pipeline: la coincidencia es exacta, sin
    lematizar ni ignorar tildes.
    """
    claves = [p.strip() for p in palabras if p and p.strip()]
    html_texto = escape(texto)
    if not claves:
        return html_texto, []
    # Las más largas primero: «frente amplio» antes que «frente».
    escapadas = sorted({escape(p) for p in claves}, key=len, reverse=True)
    patron = re.compile(r"(?<!\w)(" + "|".join(re.escape(p).replace(r"\ ", r"\s+") for p in escapadas)
                        + r")(?!\w)", re.IGNORECASE)
    vistas: set[str] = set()

    def marcar(m: re.Match) -> str:
        vistas.add(re.sub(r"\s+", " ", m.group(0)).lower())
        return f"{_MARCA}{m.group(0)}</mark>"

    html_texto = patron.sub(marcar, html_texto)
    return html_texto, [p for p in claves if escape(p).lower() in vistas]


def celda_miles(valor) -> str:
    """El formato de una celda con una cantidad; vacía si no hay dato."""
    return "" if valor is None or valor != valor else numero(int(valor))


def con_miles(df, columnas: list[str]):
    """Una tabla con sus cantidades con punto de miles, como `numero()`. Con
    `Styler`: cambia lo que se ve, pero Streamlit sigue ordenando por el
    número (pasarlas a texto ordenaría "1.000" antes que "200"). En
    `column_config`, esas columnas no llevan `format`: lo pisaría."""
    return df.style.format({c: celda_miles for c in columnas if c in df.columns})


def metric_card(key: str, color: str, icon: str, label: str, value, help: str | None = None) -> None:
    """Un número en su tarjeta, con el ícono de color de lo que cuenta. La `key`
    tiene que empezar con `tarjeta_`: así entra y se levanta como todas (ver
    MOVIMIENTO_CSS). Si lleva el valor, la tarjeta vuelve a entrar cuando cambia."""
    with st.container(border=True, height="stretch", key=key):
        st.markdown(f":{color}[:material/{icon}:] {label}", help=help)
        st.metric(label, value, label_visibility="collapsed")


def metric_row(cards: list[tuple], prefix: str = "tarjeta_", with_value: bool = False,
               start: int = 0) -> None:
    """Una fila de `metric_card`, una columna por tarjeta. Cada tarjeta es
    `(color, ícono, título, valor)` y, opcional, la ayuda como quinto elemento.
    La key de cada una es `prefix` + su posición (desde `start`); con
    `with_value` lleva además el valor, y la tarjeta cuyo número cambia vuelve
    a entrar con su animación (ver MOVIMIENTO_CSS)."""
    for i, (col, card) in enumerate(zip(st.columns(len(cards)), cards), start=start):
        color, icon, label, value = card[:4]
        key = f"{prefix}{i}" + (f"_v{value}" if with_value else "")
        with col:
            metric_card(key, color, icon, label, value, help=card[4] if len(card) > 4 else None)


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
        color = _COLOR_NIVEL.get(nivel, "var(--rt-gris)")

        extras = " ".join(
            f"{k}={v}"
            for k, v in linea.items()
            if k not in ("ts", "level", "event")
        )
        # `extras` arrastra texto del corpus: el recolector loguea el título del
        # hilo y el nombre del foro.
        filas.append(
            f"<div class='log-linea'>"
            f"<span class='log-ts'>{escape(ts)}</span> "
            f"<span style='color:{color};font-weight:600'>{escape(nivel):<7}</span> "
            f"<span class='log-event'>{escape(evento)}</span> "
            f"<span class='log-campo'>{escape(extras)}</span>"
            f"</div>"
        )

    st.markdown(f"{_LOG_CSS}<div class='log'>{''.join(filas)}</div>", unsafe_allow_html=True)
