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
    - "etiquetar": reemplaza la fecha/hora por la etiqueta "etq_fecha" o
      "etq_hora" (según qué haya matcheado), como token permanente.
    - "borrar": la saca del texto.
  Sólo se reconocen fechas con número de mes (20/09/2026, 2026-09-20) o con
  el nombre del mes escrito ("20 de setiembre", "3 de ene"); "2 de ellos" no
  es una fecha.
- `digitos`: "proteger" | "etiquetar" | "borrar" | None (default None). Mismo
  mecanismo que `fecha_hora` pero para números sueltos que no formaban parte
  de una fecha/hora ya resuelta arriba (por eso este bloque corre después);
  "etiquetar" deja "etq_num" y "borrar" los saca ("covid19" -> "covid").
- `quitar_simbolos`: bool (default false). Saca todo lo que no sea letra,
  número ni espacio, por categoría de Unicode y no por lista: signos y
  símbolos ("°", "•", "´", "€", "❯") se cambian por un espacio, y los
  caracteres invisibles (guion blando, marcas de dirección) se sacan sin
  dejar espacio, salvo el espacio de ancho cero, que sí separa palabras.
  Incluye toda la puntuación, así que con esta opción `quitar_puntuacion`
  no cambia nada. Además decodifica las entidades HTML que traen algunos
  recolectores ("&amp;", "&#x200B;"): sin eso, sacarles el "&" y el ";" las
  dejaba como palabras ("amp", "x200B"). También arregla las tildes que no
  vienen pegadas a su letra: compone las que llegan como marca combinante
  aparte ("a" + U+0301 pasa a ser "á"; si no, `\\w+` corta la palabra en la
  marca), saca sin dejar espacio el acento escrito como carácter suelto en
  medio de una palabra ("m´ás" -> "más", "oposici´on" -> "oposicion") y
  borra las marcas que quedan sin letra (texto tachado, selectores de
  variante). En las escrituras que anotan las vocales con marcas (árabe,
  hindi, tailandés) eso deja las palabras sin vocales. Es una opción aparte,
  apagada por default, para que los pipelines que ya corrieron sigan dando
  lo mismo.
- `hashtags_libreria`: "camelcase" | "wordninja" | None (default None, no se
  segmentan). Separa "#TodoEstaBien" en "Todo Esta Bien" antes de que
  `quitar_puntuacion` le saque el `#` y lo deje pegado.
    - "camelcase": corta en los cambios de minúscula a mayúscula y entre
      letras y números, con una regex (sin librerías ni corpus). Es la
      opción recomendada para español: cubre el caso más común en redes
      ("TodoEstaBien", "Uruguay2030") y no depende de ningún idioma. Lo que
      viene todo en minúsculas ("#todoestabien") queda como una sola palabra.
    - "wordninja": segmenta por frecuencia de palabras, así que también corta
      hashtags en minúsculas, pero su lista de frecuencias es de inglés; para
      español hay que construir un `wordninja.LanguageModel` con un corpus
      propio, cosa que este paso no hace todavía.
- `emoji_accion`: "borrar" | "etiquetar" (default "borrar"). Los emojis se
  resuelven antes que las fechas y los dígitos, para que un emoji de tecla
  ("1️⃣") salga entero y no pierda primero el número.
- `emoji_formato`: "texto" | "token" (default "texto"; sólo aplica con
  `emoji_accion: "etiquetar"`). Qué se deja en lugar del emoji:
    - "texto": la descripción como palabras sueltas ("cara sonriendo"). Es lo
      que mejor entienden los modelos de embeddings y los LLM.
    - "token": la descripción como un único token, "emoji_cara_sonriendo",
      protegido de la puntuación y de las minúsculas. Pensado para modelos
      de bolsa de palabras (LDA, BTM), donde "cara" y "sonriendo" sueltas se
      mezclarían con esas mismas palabras escritas en el mensaje.
- `emoji_libreria`: "emoji" | "demoji" (default "emoji"). Usa una librería
  dedicada en vez de rangos Unicode a mano (cubren banderas de países,
  variantes de piel/género, secuencias ZWJ, etc.). "emoji" trae las
  descripciones en español cuando existen (si no, cae al inglés); "demoji"
  las trae siempre en inglés.

Las etiquetas ("etq_fecha", "etq_hora", "etq_num", "emoji_...") pasan por el
mismo mecanismo de placeholder que "proteger": así `quitar_puntuacion` no les
saca el "_" y, al no ser palabras del español, no se confunden con "fecha" u
"hora" escritas en el mensaje cuando se aplica `minusculas`.

Con `quitar_urls: false` o `quitar_menciones: false`, las URLs y menciones
también se protegen: salen intactas (con sus "/", "." y "@", y sin pasar a
minúsculas) en vez de quedar partidas por `quitar_puntuacion`
("http sitio com 2026") o con fechas y números etiquetados adentro.

Sin `params` (o con `{}`) sólo corren los booleanos con su default (urls,
menciones y puntuación se sacan; minúsculas no se aplica) y el bloque de
emojis con su default ("borrar" con la librería "emoji"); fecha/hora, dígitos
y hashtags quedan sin tocar porque no tienen default implícito.
"""

import html
import re
import unicodedata
from functools import lru_cache

from . import step

# Compilados a nivel de módulo: este paso corre por mensaje en un backfill de
# millones de filas, y no tiene sentido recompilar el mismo patrón cada vez.

# Sólo entidades completas, con su ";". `html.unescape` sobre el texto entero
# también convierte las viejas sin ";" ("&reg", "&para"), y rompería cosas
# como "?a=1&region=uy".
_HTML_ENTITY_RE = re.compile(r"&(?:#\d+|#x[0-9a-f]+|[a-z][a-z0-9]*);", re.IGNORECASE)

_URL_RE = re.compile(r"(https?://\S+|www\.\S+)", re.IGNORECASE)

_MENTION_RE = re.compile(r"(?<!\w)@\w+")

_HASHTAG_RE = re.compile(r"(?<!\w)#(\w+)")

# string.punctuation es ASCII y se queda corto para español (¿ ¡ « » " ' — –
# etc.), así que se arma la clase de caracteres a mano en vez de importarlo.
_PUNCTUATION_RE = re.compile(
    r"""[!"#$%&'()*+,\-./:;<=>?@\[\\\]^_`{|}~¿¡«»“”‘’—–…]"""
)

_WHITESPACE_RE = re.compile(r"\s+")

# Acento, acento grave o diéresis escritos como carácter aparte en medio de
# una palabra ("m´ás", "coalici`on"). Sólo entre letras: sueltos son un
# símbolo más, y los saca `_SYMBOL_TABLE` dejando un espacio.
_LOOSE_ACCENT_RE = re.compile(r"(?<=[^\W\d_])[´`¨](?=[^\W\d_])")

_ZERO_WIDTH_SPACE = 0x200B


class _SymbolTable(dict):
    """Tabla para `str.translate` de `quitar_simbolos` (ver docstring del
    módulo). Decide por la categoría Unicode de cada carácter y se va llenando
    sola con los que aparecen, en vez de recorrer todo Unicode al importar.

    Las marcas combinantes (categoría M) que llegan hasta acá son las que no
    se pudieron componer con su letra al principio de `execute`: se sacan sin
    dejar espacio, igual que los invisibles.

    Los placeholders de "proteger" son de uso privado (categoría Co), así que
    pasan de largo: lo protegido y las etiquetas no se tocan.
    """

    def __missing__(self, code: int):
        category = unicodedata.category(chr(code))
        if category[0] in "PS" or code == _ZERO_WIDTH_SPACE:
            replacement = " "
        elif category == "Cf" or category[0] == "M":
            replacement = ""
        else:
            replacement = code
        self[code] = replacement
        return replacement


_SYMBOL_TABLE = _SymbolTable()

# --- Fechas y horas -------------------------------------------------------
# Cobertura pensada para el ruido típico de redes sociales, no para parseo
# exhaustivo de fechas en lenguaje natural (para eso existe `dateparser`,
# ver requirements.txt; queda afuera de este paso para no pagar el costo de
# esa librería en cada mensaje sólo para "encontrar" la fecha, no parsearla).
#
# Meses completos y abreviados; "setiembre"/"set" es la forma más usada en
# Uruguay. Los más largos van primero para que la alternancia no corte
# "septiembre" en "sep".
_MESES = (
    r"enero|febrero|marzo|abril|mayo|junio|julio|agosto|septiembre|setiembre"
    r"|octubre|noviembre|diciembre|ene|feb|mar|abr|may|jun|jul|ago|sept|sep"
    r"|set|oct|nov|dic"
)

_DATE_RE = re.compile(
    rf"""
    \b(
        \d{{1,2}}[/\-.]\d{{1,2}}[/\-.]\d{{2,4}}                  # 20/09/2026, 20-09-26
        | \d{{4}}[/\-.]\d{{1,2}}[/\-.]\d{{1,2}}                  # 2026-09-20 (ISO)
        | \d{{1,2}}\s+de\s+(?:{_MESES})\.?(?:\s+(?:de\s+)?\d{{2,4}})?  # 20 de setiembre (de 2026)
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

# Partes de un hashtag para "camelcase": una palabra que puede arrancar con
# mayúscula ("Todo"), una sigla en mayúsculas que no sigue en minúsculas
# ("PIB" en "PIBcrece" no, "ONU" en "ONUMujeres" sí) o un número.
_CAMELCASE_RE = re.compile(
    r"[A-ZÁÉÍÓÚÜÑ]?[a-záéíóúüñ]+|[A-ZÁÉÍÓÚÜÑ]+(?![a-záéíóúüñ])|\d+"
)

_VALID_FECHA_HORA = ("proteger", "etiquetar", "borrar")
_VALID_DIGITOS = ("proteger", "etiquetar", "borrar")
_VALID_HASHTAG_LIBS = ("camelcase", "wordninja")
_VALID_EMOJI_ACCIONES = ("borrar", "etiquetar")
_VALID_EMOJI_FORMATOS = ("texto", "token")
_VALID_EMOJI_LIBS = ("emoji", "demoji")

# Placeholder de "proteger": caracteres del área de uso privado de Unicode
# (U+E000 en adelante). No son letras ni dígitos, así que ni `_PUNCTUATION_RE`
# ni `_DIGITS_RE` ni un futuro `.lower()` los tocan, y el índice va codificado
# también en esa misma área (U+E010..U+E019 para 0-9) para que no aparezca
# ningún dígito ASCII de por medio que el paso de dígitos pudiera "encontrar"
# y procesar de nuevo por error.
_PLACEHOLDER_OPEN = ""
_PLACEHOLDER_CLOSE = ""
_PLACEHOLDER_DIGIT_BASE = 0xE010


def _make_placeholder(index: int) -> str:
    body = "".join(chr(_PLACEHOLDER_DIGIT_BASE + int(d)) for d in str(index))
    return f"{_PLACEHOLDER_OPEN}{body}{_PLACEHOLDER_CLOSE}"


def _protect(value: str, protected: list, separate: bool = False) -> str:
    """Guarda `value` en `protected` (in/out, compartida por todo el
    `execute`) y devuelve el placeholder que lo referencia. El valor vuelve
    tal cual en `_restore_placeholders`, al final del paso.

    `separate` rodea el placeholder de espacios: se usa para las etiquetas,
    que no tienen que quedar pegadas a la palabra vecina ("covid19" ->
    "covid etq_num"), y no para "proteger", que deja el original en su lugar
    exacto ("covid19" sigue siendo "covid19").
    """
    protected.append(value)
    placeholder = _make_placeholder(len(protected) - 1)
    return f" {placeholder} " if separate else placeholder


def _protect_or_replace(text: str, pattern: re.Pattern, mode: str, label: str,
                         protected: list) -> str:
    """Aplica `pattern` sobre `text` según `mode`:

    - "proteger": protege el match original tal cual.
    - "etiquetar": protege `label` en lugar del match, para que ni la
      puntuación ni las minúsculas lo modifiquen (ver docstring del módulo).
    - "borrar": reemplaza el match por un espacio (evita pegar palabras que
      quedaban separadas sólo por la fecha/hora sacada).
    """
    if mode == "proteger":
        return pattern.sub(lambda match: _protect(match.group(0), protected), text)

    if mode == "etiquetar":
        return pattern.sub(lambda match: _protect(label, protected, separate=True), text)

    # mode == "borrar"
    return pattern.sub(" ", text)


def _restore_placeholders(text: str, protected: list) -> str:
    """Inversa de `_protect`: vuelve a poner el texto guardado donde había
    quedado un placeholder. Se hace al final de `execute`, después de
    minúsculas y de sacar puntuación, para que lo protegido salga
    exactamente como se guardó.
    """
    if not protected:
        return text
    for index, original in enumerate(protected):
        text = text.replace(_make_placeholder(index), original)
    return text


def _segment_camelcase(word: str) -> list[str]:
    return _CAMELCASE_RE.findall(word) or [word]


@lru_cache(maxsize=None)
def _get_hashtag_segmenter(library: str):
    """Devuelve una función `palabra_sin_numeral: str -> list[str]`, con la
    librería ya inicializada (lo caro de instanciar se cachea por librería,
    no por mensaje).
    """
    if library == "camelcase":
        return _segment_camelcase

    if library == "wordninja":
        import wordninja

        return wordninja.split

    raise ValueError(
        f"clean_noise no reconoce la librería de hashtags '{library}'. "
        f"Opciones válidas: {', '.join(_VALID_HASHTAG_LIBS)}."
    )


def _emoji_description_words(description: str) -> list[str]:
    """':cara_sonriendo:' (emoji) o 'flag: Uruguay' (demoji) ->
    ['cara', 'sonriendo'] / ['flag', 'uruguay']."""
    return re.findall(r"[^\W_]+", description.lower())


@lru_cache(maxsize=None)
def _get_emoji_replacer(library: str):
    """Devuelve `reemplazar(text, reemplazo_fn) -> str`, que cambia cada emoji
    de `text` por `reemplazo_fn(descripcion)`, con la librería ya importada.

    Se reemplaza emoji por emoji (y no con `demojize` sobre el texto entero y
    una limpieza posterior de ':' y '_'), para que esa limpieza no toque los
    ':' y '_' que el mensaje ya traía por su cuenta.
    """
    if library == "emoji":
        import emoji as emoji_lib

        # Las traducciones no vienen cargadas en `EMOJI_DATA` por default: sin
        # esto, `data["es"]` no existe y todo caería al inglés.
        emoji_lib.config.load_language("es")

        def _replace(text: str, replacement) -> str:
            def _one(chars: str, data: dict) -> str:
                return replacement(data.get("es") or data.get("en") or "")
            return emoji_lib.replace_emoji(text, replace=_one)

        return _replace

    if library == "demoji":
        import demoji

        def _replace(text: str, replacement) -> str:
            # Los más largos primero: una secuencia ZWJ (familia, bandera)
            # contiene emojis simples que no se tienen que reemplazar sueltos.
            found = demoji.findall(text)
            for chars in sorted(found, key=len, reverse=True):
                text = text.replace(chars, replacement(found[chars]))
            return text

        return _replace

    raise ValueError(
        f"clean_noise no reconoce la librería de emojis '{library}'. "
        f"Opciones válidas: {', '.join(_VALID_EMOJI_LIBS)}."
    )


def _validate_option(params: dict, key: str, valid: tuple, default=None,
                     allow_none: bool = True):
    value = params.get(key, default)
    if value is None and allow_none:
        return None
    if value not in valid:
        opciones = f"{valid} o None" if allow_none else f"{valid}"
        raise ValueError(
            f"clean_noise: '{key}' tiene que ser uno de {opciones}. "
            f"Recibido: {value!r}."
        )
    return value


@step("clean_noise")
def execute(text: str, params: dict) -> str:
    # Se validan todas las opciones antes de tocar el texto: un params_p mal
    # escrito falla igual en el primer mensaje, contenga o no fechas/emojis.
    fecha_hora = _validate_option(params, "fecha_hora", _VALID_FECHA_HORA)
    digitos = _validate_option(params, "digitos", _VALID_DIGITOS)
    hashtags_libreria = _validate_option(params, "hashtags_libreria", _VALID_HASHTAG_LIBS)
    emoji_accion = _validate_option(params, "emoji_accion", _VALID_EMOJI_ACCIONES,
                                    default="borrar", allow_none=False)
    emoji_formato = _validate_option(params, "emoji_formato", _VALID_EMOJI_FORMATOS,
                                     default="texto", allow_none=False)
    emoji_libreria = _validate_option(params, "emoji_libreria", _VALID_EMOJI_LIBS,
                                      default="emoji", allow_none=False)

    quitar_simbolos = params.get("quitar_simbolos", False)

    protected: list = []

    # 0. Entidades HTML, antes que todo: recién decodificadas se ve qué eran
    #    (un "&", un espacio de ancho cero) y las tratan los bloques de abajo.
    #    Después las tildes: NFC junta cada marca combinante con su letra, y
    #    los acentos sueltos se sacan acá porque `quitar_puntuacion` cambia
    #    el "`" por un espacio y partiría la palabra.
    if quitar_simbolos:
        text = _HTML_ENTITY_RE.sub(lambda match: html.unescape(match.group(0)), text)
        text = unicodedata.normalize("NFC", text)
        text = _LOOSE_ACCENT_RE.sub("", text)

    # 1. URLs y menciones primero: contienen dígitos, fechas ("/2026/09/20/")
    #    y '#' de anclas que los bloques de abajo procesarían por error. Si no
    #    se sacan, se protegen por el mismo motivo (ver docstring del módulo).
    if params.get("quitar_urls", True):
        text = _URL_RE.sub(" ", text)
    else:
        text = _URL_RE.sub(lambda match: _protect(match.group(0), protected), text)

    if params.get("quitar_menciones", True):
        text = _MENTION_RE.sub(" ", text)
    else:
        text = _MENTION_RE.sub(lambda match: _protect(match.group(0), protected), text)

    # 2. Emojis: por librería en vez de por rango Unicode a mano (ver
    #    docstring del módulo). Van antes que fechas, dígitos y hashtags
    #    porque los emojis de tecla ("1️⃣", "#️⃣") son un dígito o un "#"
    #    seguido de marcas: si esos bloques se llevan el carácter primero, la
    #    librería ya no reconoce el emoji y queda el recuadro suelto. Con
    #    `emoji_formato: "texto"`, el número de la descripción ("teclas 1")
    #    lo trata `digitos` como a cualquier otro.
    replace_emojis = _get_emoji_replacer(emoji_libreria)
    if emoji_accion == "borrar":
        text = replace_emojis(text, lambda description: " ")
    elif emoji_formato == "texto":
        text = replace_emojis(
            text, lambda description: f" {' '.join(_emoji_description_words(description))} "
        )
    else:
        text = replace_emojis(
            text,
            lambda description: _protect(
                "_".join(["emoji", *_emoji_description_words(description)]),
                protected,
                separate=True,
            ),
        )

    # 3. Fecha y hora: antes que dígitos y puntuación, porque contienen los
    #    dígitos y los separadores ("/", "-", ":") que esos pasos tocarían.
    if fecha_hora is not None:
        text = _protect_or_replace(text, _DATE_RE, fecha_hora, "etq_fecha", protected)
        text = _protect_or_replace(text, _TIME_RE, fecha_hora, "etq_hora", protected)

    # 4. Dígitos sueltos que no formaban parte de una fecha/hora ya resuelta
    #    arriba (esas ya no tienen dígitos ASCII sueltos: quedaron protegidas,
    #    etiquetadas o borradas).
    if digitos is not None:
        text = _protect_or_replace(text, _DIGITS_RE, digitos, "etq_num", protected)

    # 5. Hashtags: se segmentan mientras el '#' todavía está para poder
    #    ubicar el límite de la palabra con precisión.
    if hashtags_libreria is not None:
        segment = _get_hashtag_segmenter(hashtags_libreria)
        text = _HASHTAG_RE.sub(lambda match: " ".join(segment(match.group(1))), text)

    if params.get("quitar_puntuacion", True):
        text = _PUNCTUATION_RE.sub(" ", text)

    if quitar_simbolos:
        text = text.translate(_SYMBOL_TABLE)

    if params.get("minusculas", False):
        text = text.lower()

    # 6. Restaurar lo protegido (el original o la etiqueta), después de
    #    minúsculas y de sacar puntuación para que ninguno de los dos pasos
    #    anteriores lo haya podido tocar.
    text = _restore_placeholders(text, protected)

    # Cada sustitución de arriba deja un espacio en el lugar de lo que sacó,
    # para no pegar palabras que quedaban separadas sólo por la URL/emoji/etc.
    # Esto colapsa esos espacios sueltos al final, no antes.
    return _WHITESPACE_RE.sub(" ", text).strip()
