"""Paso que saca ruido superficial del texto: URLs, menciones, emojis y
puntuación.

No toca stopwords ni ortografía — esto es limpieza de "basura" que no aporta
señal para tópicos (un link, un @usuario, un emoji) y que además rompe la
tokenización de los pasos que vienen después si se deja pasar. Por eso suele
ir primero en el pipeline, aunque nada acá lo obliga.

Cada tipo de ruido se puede desactivar por separado desde `params`, todos
prendidos por default:

    {"modulo": "clean_noise", "quitar_urls": False}

quita todo menos las URLs. Sin `params` (o con `{}`) se aplican los cuatro.

Los emojis se identifican por rango de código Unicode en vez de con una
librería aparte (como `emoji`): son rangos estables del estándar y no vale la
pena una dependencia nueva sólo para esto. La lista de rangos cubre los
bloques más comunes, no absolutamente todo el plano Unicode de símbolos —
alcanza para el ruido real de redes sociales.
"""

import re

from . import paso

# Compilados a nivel de módulo: este paso corre por mensaje en un backfill de
# millones de filas, y no tiene sentido recompilar el mismo patrón cada vez.

_URL_RE = re.compile(r"(https?://\S+|www\.\S+)", re.IGNORECASE)

_MENCION_RE = re.compile(r"(?<!\w)@\w+")

_EMOJI_RE = re.compile(
    "["
    "\U0001F300-\U0001F5FF"  # símbolos y pictogramas
    "\U0001F600-\U0001F64F"  # emoticones
    "\U0001F680-\U0001F6FF"  # transporte y mapas
    "\U0001F700-\U0001F77F"  # símbolos alquímicos
    "\U0001F780-\U0001F7FF"  # formas geométricas extendidas
    "\U0001F800-\U0001F8FF"  # flechas suplementarias
    "\U0001F900-\U0001F9FF"  # símbolos suplementarios y pictogramas
    "\U0001FA00-\U0001FA6F"  # símbolos de ajedrez, etc.
    "\U0001FA70-\U0001FAFF"  # objetos suplementarios
    "\U00002600-\U000026FF"  # símbolos varios
    "\U00002700-\U000027BF"  # dingbats
    "\U0001F1E0-\U0001F1FF"  # banderas (pares de indicadores regionales)
    "\U00002B00-\U00002BFF"  # flechas y símbolos varios
    "\U0000FE0F"             # variation selector (fuerza estilo emoji)
    "]+",
    flags=re.UNICODE,
)

# string.punctuation es ASCII y se queda corto para español (¿ ¡ « » " ' — –
# etc.), así que se arma la clase de caracteres a mano en vez de importarlo.
_PUNTUACION_RE = re.compile(
    r"""[!"#$%&'()*+,\-./:;<=>?@\[\\\]^_`{|}~¿¡«»“”‘’—–…]"""
)

_ESPACIOS_RE = re.compile(r"\s+")


@paso("clean_noise")
def ejecutar(texto: str, params: dict) -> str:
    if params.get("quitar_urls", True):
        texto = _URL_RE.sub(" ", texto)

    if params.get("quitar_menciones", True):
        texto = _MENCION_RE.sub(" ", texto)

    if params.get("quitar_emojis", True):
        texto = _EMOJI_RE.sub(" ", texto)

    if params.get("quitar_puntuacion", True):
        texto = _PUNTUACION_RE.sub(" ", texto)

    # Cada sustitución de arriba deja un espacio en el lugar de lo que sacó,
    # para no pegar palabras que quedaban separadas sólo por la URL/emoji/etc.
    # Esto colapsa esos espacios sueltos al final, no antes.
    return _ESPACIOS_RE.sub(" ", texto).strip()
