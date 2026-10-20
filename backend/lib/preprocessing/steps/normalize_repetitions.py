"""Paso que normaliza las repeticiones propias de redes: letras estiradas
("noooo" -> "no", "holaaa" -> "hola") y, opcionalmente, risas ("jajajaja",
"jeje", "xd").

Son la misma palabra escrita de cientos de formas: en el pipeline de bolsa de
palabras había 27.714 alargamientos y 3.965 risas distintas, que una lista de
stopwords no puede enumerar. Va antes de `expand_slang` y `delete_stopwords`,
para que la forma ya normalizada ("no", "que") la encuentren esas listas.

`params_p` se ve así:

    {"modulo": "normalize_repetitions", "risas": "borrar"}

- Letras: una letra repetida 3 veces o más queda en una sola. Se probó contra
  el vocabulario de ese pipeline: dejando una, el 90% de los alargamientos
  queda en una palabra conocida; dejando dos ("holaa"), el 83%. Las letras
  dobles no se tocan ("llegar", "leer", "acción"), así que lo que se pierde
  son los pocos casos en los que la palabra llevaba doble ("leeer" -> "ler").
  No se tocan los números ("1000000") ni los números romanos ("xviii").
- `risas`: "unificar" | "borrar" | None (default None, no se tocan).
    - "unificar": toda risa pasa a ser "jaja", un único token.
    - "borrar": se saca del texto.
  Se reconocen las de "j" ("jaja", "jajaj", "ajajaja", "jeje", "ja", "jaj"),
  las de "h" ("haha"), "xd" y "xdxd", "jsjs" y "lol", después de colapsar las
  letras ("jaaaa" -> "ja"). Hacen falta dos sílabas, o una cerrada con otra
  "j" ("jaj"), así que "hijo", "caja" u "ojo" no son risas.

Los tokens con "_" se dejan tal cual, igual que en `lemmatize.py`: son las
etiquetas que agrega `clean_noise`.
"""

import re

from . import step

_TOKEN_RE = re.compile(r"\w+", re.UNICODE)
_WHITESPACE_RE = re.compile(r"\s+")

# Una letra (no dígito ni "_") seguida de sí misma dos veces o más. Con
# IGNORECASE la referencia también calza con la otra caja ("NOOoo").
_REPEATED_LETTER_RE = re.compile(r"([^\W\d_])\1{2,}", re.IGNORECASE)

# Números romanos hasta 399, que son los que llevan una letra triple sin ser
# un alargamiento ("xviii", "xxiii"). "mmm" y "ccc" quedan afuera a propósito:
# en redes son una interjección, no 3000 ni 300.
_ROMAN_RE = re.compile(r"(?:xc|xl|l?x{0,3})(?:ix|iv|v?i{0,3})", re.IGNORECASE)

_VOWELS = "aeiouáéíóú"
_LAUGH_RE = re.compile(
    rf"(?:[{_VOWELS}]?(?:j+[{_VOWELS}]+){{2,}}j*"  # jaja, jajaj, ajajaja, jejeje
    rf"|[{_VOWELS}]?j+[{_VOWELS}]+j+"              # jaj, jaaj, ajaj
    rf"|(?:h+[{_VOWELS}]+){{2,}}h*"                # haha, hehe
    r"|j[aei]|(?:xd+)+x?|(?:js){2,}j?|lo+l+)",     # ja, xd, xdxd, jsjs, lol
    re.IGNORECASE,
)

_VALID_RISAS = ("unificar", "borrar")
_UNIFIED_LAUGH = "jaja"


def _is_label(token: str) -> bool:
    """Etiqueta de `clean_noise`, que no se toca (ver docstring)."""
    return "_" in token


@step("normalize_repetitions")
def execute(text: str, params: dict) -> str:
    risas = params.get("risas")
    if risas is not None and risas not in _VALID_RISAS:
        raise ValueError(
            f"normalize_repetitions: 'risas' tiene que ser uno de {_VALID_RISAS} "
            f"o None. Recibido: {risas!r}."
        )

    def _normalize_word(match: re.Match) -> str:
        word = match.group(0)
        if _is_label(word) or _ROMAN_RE.fullmatch(word):
            return word
        word = _REPEATED_LETTER_RE.sub(r"\1", word)
        if risas is not None and _LAUGH_RE.fullmatch(word):
            return _UNIFIED_LAUGH if risas == "unificar" else ""
        return word

    text = _TOKEN_RE.sub(_normalize_word, text)
    if risas == "borrar":
        # Sacar un token deja el espacio que lo rodeaba, igual que en
        # delete_stopwords.
        text = _WHITESPACE_RE.sub(" ", text).strip()
    return text
