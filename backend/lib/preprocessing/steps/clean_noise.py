"""Paso que saca ruido superficial del texto: URLs, menciones, fechas/horas,
dígitos, hashtags, emojis y puntuación; opcionalmente pasa todo a minúsculas.

No toca stopwords ni ortografía: esto es limpieza de "basura" (o de señal
ambigua, como fechas y números) que rompe la tokenización de los pasos que
vienen después si se deja pasar tal cual. Por eso suele ir primero en el
pipeline, aunque nada acá lo obliga.

Cada tipo de ruido se controla por separado desde `params`. Los booleanos
(`quitar_urls`, `quitar_menciones`, `quitar_puntuacion`, `minusculas`) tienen
default explícito, documentado en cada `params.get(...)`. Las opciones que no
son on/off sino "qué hacer con esto" se piden como string, sin default
implícito salvo que se diga lo contrario:

    {"modulo": "clean_noise", "fecha_hora": "etiquetar", "digitos": "proteger"}

- `fecha_hora`: "proteger" | "etiquetar" | "borrar" | None (default None, no
  se tocan fechas/horas).
    - "proteger": reemplaza cada fecha/hora encontrada por un placeholder
      interno (caracteres de uso privado de Unicode, invisibles e inmunes a
      los regex de dígitos/puntuación de más abajo) y la restaura tal cual
      estaba al final del paso. Sirve para que `quitar_puntuacion` no rompa
      "20/09/2026" en "20 09 2026" perdiendo los separadores, sin necesidad
      de mover este paso a otro lugar del pipeline.
    - "etiquetar": reemplaza la fecha/hora por la etiqueta literal "FECHA" u
      "HORA" (según qué haya matcheado), como token de reemplazo permanente.
    - "borrar": la saca del texto.
- `digitos`: "proteger" | "etiquetar" | None (default None). Mismo mecanismo
  que `fecha_hora` pero para números sueltos que no formaban parte de una
  fecha/hora ya resuelta arriba (por eso este bloque corre después). No tiene
  opción "borrar" a propósito: si se quiere sacar números del todo, alcanza
  con no protegerlos/etiquetarlos y dejar que otro paso los filtre, o pedirlo
  como una mejora aparte si hace falta.
- `hashtags_libreria`: "ekphrasis" | "wordninja" | None (default None, no se
  segmentan). Separa "#TodoEstaBien" en "Todo Esta Bien" antes de que
  `quitar_puntuacion` le saque el `#` y lo deje pegado. Ambas librerías traen
  corpus de segmentación en inglés por default:
    - "ekphrasis" (`ekphrasis.classes.segmenter.Segmenter`) sólo trae corpus
      "english"/"twitter", no español.
    - "wordninja" usa por default una lista de frecuencia de palabras en
      inglés; para español hay que construir un `wordninja.LanguageModel`
      con un corpus propio, cosa que este paso no hace todavía.
  Para hashtags en español el resultado puede ser pobre hasta que se cargue
  un corpus/modelo en español para alguna de las dos. Se deja igual como
  opción porque separa razonablemente bien casos con mayúsculas internas
  ("TodoEstaBien") sin depender del corpus.
- `emoji_accion`: "borrar" | "etiquetar" (default "borrar", mantiene el
  comportamiento anterior de sacar emojis).
- `emoji_libreria`: "emoji" | "demoji" (default "emoji"). Reemplaza el
  detector por rango Unicode de la versión anterior de este paso por una
  librería dedicada (cubren más casos: banderas de países específicos,
  variantes de piel/género, secuencias ZWJ, etc.). "demoji" cachea su tabla
  de códigos en disco la primera vez y la descarga de internet si no la
  encuentra; si el contenedor no tiene salida a internet, falla la primera
  vez que se usa (mismo tipo de problema que `autocorrect` en
  `normalize_orthography.py`). "emoji" no tiene esa dependencia porque trae
  los datos empaquetados.
  Cuando `emoji_accion` es "etiquetar", la salida cruda de las librerías es
  del estilo ":cara_sonriendo_con_ojos_de_corazon:" (emoji, con `language="es"`
  cuando el paquete trae esa traducción) o ":smiling_face_with_heart_eyes:"
  (demoji, siempre en inglés). Esos dos puntos y guiones bajos son ruido para
  los pasos de después (tokenización, stopwords), así que se limpian acá
  mismo antes de devolver el texto: se sacan los `:` y los `_` se cambian por
  espacio, dejando "cara sonriendo con ojos de corazon" como texto plano.

Sin `params` (o con `{}`) sólo corren los booleanos con su default (urls,
menciones y puntuación se sacan; minúsculas no se aplica) y el bloque de
emojis con su default ("borrar" con la librería "emoji"); fecha/hora, dígitos
y hashtags quedan sin tocar porque no tienen default implícito.
"""

import re
from functools import lru_cache

from . import step

# Compilados a nivel de módulo: este paso corre por mensaje en un backfill de
# millones de filas, y no tiene sentido recompilar el mismo patrón cada vez.

_URL_RE = re.compile(r"(https?://\S+|www\.\S+)", re.IGNORECASE)

_MENTION_RE = re.compile(r"(?<!\w)@\w+")

_HASHTAG_RE = re.compile(r"(?<!\w)#(\w+)")

# string.punctuation es ASCII y se queda corto para español (¿ ¡ « » " ' — –
# etc.), así que se arma la clase de caracteres a mano en vez de importarlo.
_PUNCTUATION_RE = re.compile(
    r"""[!"#$%&'()*+,\-./:;<=>?@\[\\\]^_`{|}~¿¡«»“”‘’—–…]"""
)

_WHITESPACE_RE = re.compile(r"\s+")

# --- Fechas y horas -------------------------------------------------------
# Cobertura pensada para el ruido típico de redes sociales, no para parseo
# exhaustivo de fechas en lenguaje natural (para eso existe `dateparser`,
# ver requirements.txt; queda afuera de este paso para no pagar el costo de
# esa librería en cada mensaje sólo para "encontrar" la fecha, no parsearla).
_DATE_RE = re.compile(
    r"""
    \b(
        \d{1,2}[/\-.]\d{1,2}[/\-.]\d{2,4}                     # 20/09/2026, 20-09-26
        | \d{4}[/\-.]\d{1,2}[/\-.]\d{1,2}                     # 2026-09-20 (ISO)
        | \d{1,2}\s+de\s+[a-záéíóúñ]+(?:\s+de\s+\d{2,4})?     # 20 de septiembre (de 2026)
    )\b
    """,
    re.IGNORECASE | re.VERBOSE,
)

_TIME_RE = re.compile(
    r"""
    \b(
        \d{1,2}:\d{2}(?::\d{2})?\s*(?:[ap]\.?m\.?|hs\.?)?     # 14:30, 9:00 pm, 20:15:00
        | \d{1,2}\s*(?:[ap]\.?m\.?|hs\.?)                     # 9am, 9 pm, 20 hs
    )\b
    """,
    re.IGNORECASE | re.VERBOSE,
)

_DIGITS_RE = re.compile(r"\d+(?:[.,]\d+)?")

_VALID_FECHA_HORA = ("proteger", "etiquetar", "borrar")
_VALID_DIGITOS = ("proteger", "etiquetar")
_VALID_HASHTAG_LIBS = ("ekphrasis", "wordninja")
_VALID_EMOJI_ACCIONES = ("borrar", "etiquetar")
_VALID_EMOJI_LIBS = ("emoji", "demoji")

# Placeholder de "proteger": caracteres del área de uso privado de Unicode
# (U+E000 en adelante). No son letras ni dígitos, así que ni `_PUNCTUATION_RE`
# ni `_DIGITS_RE` ni un futuro `.lower()` los tocan, y el índice va codificado
# también en esa misma área (U+E010..U+E019 para 0-9) para que no aparezca
# ningún dígito ASCII de por medio que el paso de dígitos pudiera "encontrar"
# y procesar de nuevo por error.
_PLACEHOLDER_OPEN = "\ue000"
_PLACEHOLDER_CLOSE = "\ue001"
_PLACEHOLDER_DIGIT_BASE = 0xE010


def _make_placeholder(index: int) -> str:
    body = "".join(chr(_PLACEHOLDER_DIGIT_BASE + int(d)) for d in str(index))
    return f"{_PLACEHOLDER_OPEN}{body}{_PLACEHOLDER_CLOSE}"


def _protect_or_replace(text: str, pattern: re.Pattern, mode: str, label: str,
                         protected: list) -> str:
    """Aplica `pattern` sobre `text` según `mode`:

    - "proteger": guarda el match original en `protected` (in/out, se le va
      agregando a medida que aparecen matches de distintos patrones en el
      mismo `execute`) y lo reemplaza por un placeholder que referencia esa
      posición de la lista.
    - "etiquetar": reemplaza el match por `label`.
    - "borrar": reemplaza el match por un espacio (evita pegar palabras que
      quedaban separadas sólo por la fecha/hora sacada).
    """
    if mode == "proteger":
        def _sub(match: re.Match) -> str:
            protected.append(match.group(0))
            return _make_placeholder(len(protected) - 1)
        return pattern.sub(_sub, text)

    if mode == "etiquetar":
        return pattern.sub(label, text)

    # mode == "borrar"
    return pattern.sub(" ", text)


def _restore_placeholders(text: str, protected: list) -> str:
    """Inversa de `_protect_or_replace(..., mode="proteger", ...)`: vuelve a
    poner el texto original donde había quedado un placeholder. Se hace al
    final de `execute`, después de minúsculas y de sacar puntuación, para que
    lo protegido salga exactamente como estaba en el mensaje original.
    """
    if not protected:
        return text
    for index, original in enumerate(protected):
        text = text.replace(_make_placeholder(index), original)
    return text


@lru_cache(maxsize=None)
def _get_hashtag_segmenter(library: str):
    """Devuelve una función `palabra_sin_numeral: str -> list[str]`, con la
    librería ya inicializada (lo caro de instanciar se cachea por librería,
    no por mensaje).
    """
    if library == "wordninja":
        import wordninja

        return wordninja.split

    if library == "ekphrasis":
        from ekphrasis.classes.segmenter import Segmenter

        segmenter = Segmenter(corpus="english")
        return lambda word: segmenter.segment(word).split()

    raise ValueError(
        f"clean_noise no reconoce la librería de hashtags '{library}'. "
        f"Opciones válidas: {', '.join(_VALID_HASHTAG_LIBS)}."
    )


_EMOJI_LABEL_CLEAN_RE = re.compile(r"[:_]")


def _clean_emoji_label(text: str) -> str:
    """':cara_sonriendo:' -> ' cara sonriendo '. Ver docstring del módulo,
    sección `emoji_accion`."""
    return _EMOJI_LABEL_CLEAN_RE.sub(" ", text)


@lru_cache(maxsize=None)
def _get_emoji_functions(library: str):
    """Devuelve `(borrar_fn, etiquetar_fn)`, cada una `text: str -> str`, con
    la librería ya importada."""
    if library == "emoji":
        import emoji as emoji_lib

        def _borrar(text: str) -> str:
            return emoji_lib.replace_emoji(text, replace=" ")

        def _etiquetar(text: str) -> str:
            labeled = emoji_lib.demojize(text, language="es")
            return _clean_emoji_label(labeled)

        return _borrar, _etiquetar

    if library == "demoji":
        import demoji

        def _borrar(text: str) -> str:
            return demoji.replace(text, " ")

        def _etiquetar(text: str) -> str:
            labeled = demoji.replace_with_desc(text, sep=":")
            return _clean_emoji_label(labeled)

        return _borrar, _etiquetar

    raise ValueError(
        f"clean_noise no reconoce la librería de emojis '{library}'. "
        f"Opciones válidas: {', '.join(_VALID_EMOJI_LIBS)}."
    )


@step("clean_noise")
def execute(text: str, params: dict) -> str:
    protected: list = []

    # 1. Fecha y hora: primero, porque contienen los dígitos y la puntuación
    #    (separadores "/", "-", ":") que los pasos de más abajo tocarían.
    fecha_hora = params.get("fecha_hora")
    if fecha_hora is not None:
        if fecha_hora not in _VALID_FECHA_HORA:
            raise ValueError(
                "clean_noise: 'fecha_hora' tiene que ser uno de "
                f"{_VALID_FECHA_HORA} o None. Recibido: {fecha_hora!r}."
            )
        text = _protect_or_replace(text, _DATE_RE, fecha_hora, "FECHA", protected)
        text = _protect_or_replace(text, _TIME_RE, fecha_hora, "HORA", protected)

    # 2. Dígitos sueltos que no formaban parte de una fecha/hora ya resuelta
    #    arriba (esas ya no tienen dígitos ASCII sueltos: quedaron protegidas,
    #    etiquetadas o borradas).
    digitos = params.get("digitos")
    if digitos is not None:
        if digitos not in _VALID_DIGITOS:
            raise ValueError(
                "clean_noise: 'digitos' tiene que ser uno de "
                f"{_VALID_DIGITOS} o None. Recibido: {digitos!r}."
            )
        text = _protect_or_replace(text, _DIGITS_RE, digitos, "NUM", protected)

    # 3. Hashtags: se segmentan mientras el '#' todavía está para poder
    #    ubicar el límite de la palabra con precisión.
    hashtags_libreria = params.get("hashtags_libreria")
    if hashtags_libreria is not None:
        if hashtags_libreria not in _VALID_HASHTAG_LIBS:
            raise ValueError(
                "clean_noise: 'hashtags_libreria' tiene que ser uno de "
                f"{_VALID_HASHTAG_LIBS} o None. Recibido: {hashtags_libreria!r}."
            )
        segment = _get_hashtag_segmenter(hashtags_libreria)

        def _segment_hashtag(match: re.Match) -> str:
            return " ".join(segment(match.group(1)))

        text = _HASHTAG_RE.sub(_segment_hashtag, text)

    if params.get("quitar_urls", True):
        text = _URL_RE.sub(" ", text)

    if params.get("quitar_menciones", True):
        text = _MENTION_RE.sub(" ", text)

    # 4. Emojis: por librería en vez de por rango Unicode a mano (ver
    #    docstring del módulo). Etiquetar limpia colones/guiones bajos de la
    #    salida de la librería en la misma pasada, así lo que llega a
    #    `quitar_puntuacion` ya es texto plano separado por espacios.
    emoji_accion = params.get("emoji_accion", "borrar")
    if emoji_accion not in _VALID_EMOJI_ACCIONES:
        raise ValueError(
            "clean_noise: 'emoji_accion' tiene que ser uno de "
            f"{_VALID_EMOJI_ACCIONES}. Recibido: {emoji_accion!r}."
        )
    emoji_libreria = params.get("emoji_libreria", "emoji")
    if emoji_libreria not in _VALID_EMOJI_LIBS:
        raise ValueError(
            "clean_noise: 'emoji_libreria' tiene que ser uno de "
            f"{_VALID_EMOJI_LIBS}. Recibido: {emoji_libreria!r}."
        )
    borrar_emoji, etiquetar_emoji = _get_emoji_functions(emoji_libreria)
    text = borrar_emoji(text) if emoji_accion == "borrar" else etiquetar_emoji(text)

    if params.get("quitar_puntuacion", True):
        text = _PUNCTUATION_RE.sub(" ", text)

    if params.get("minusculas", False):
        text = text.lower()

    # 5. Restaurar lo protegido, tal cual estaba en el mensaje original
    #    (incluida mayúscula/minúscula y puntuación propia de la fecha/hora
    #    o del número), después de minúsculas y de sacar puntuación para que
    #    ninguno de los dos pasos anteriores lo haya podido tocar.
    text = _restore_placeholders(text, protected)

    # Cada sustitución de arriba deja un espacio en el lugar de lo que sacó,
    # para no pegar palabras que quedaban separadas sólo por la URL/emoji/etc.
    # Esto colapsa esos espacios sueltos al final, no antes.
    return _WHITESPACE_RE.sub(" ", text).strip()
