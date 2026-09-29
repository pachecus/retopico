"""Paso que corrige ortografía palabra por palabra, con dos librerías a elegir.

`params_p` tiene que decir cuál usar explícitamente, no hay default implícito:

    {"modulo": "normalize_orthography", "libreria": "spellchecker", "idioma": "es"}
    {"modulo": "normalize_orthography", "libreria": "autocorrect", "idioma": "es"}

- "spellchecker" -> `from spellchecker import SpellChecker` (paquete
  `pyspellchecker`). `.correction(palabra)` devuelve `None` cuando no
  encuentra una sugerencia; en ese caso se deja la palabra original en vez de
  reemplazarla por texto vacío.
- "autocorrect" -> `from autocorrect import Speller` (paquete `autocorrect`).
  El objeto es directamente invocable (`speller(palabra)`); siempre devuelve
  algo, incluso si es la misma palabra.

`idioma` es el código de dos letras que cada librería espera ("es", "en", ...);
default "es" porque las listas de `hardware/` y el diccionario de Uruguay
sugieren que ese es el caso de uso principal. Ambas librerías cargan un
diccionario entero al instanciarse, por eso `_get_corrector` cachea la
instancia por (library, language, distance) con `lru_cache` en vez de crear
una por mensaje: importa en un backfill de millones de filas.

`distancia` (1 o 2, default 2) sólo existe para "spellchecker": es la
distancia de edición máxima de `SpellChecker`. `Speller` no tiene un
equivalente, así que con "autocorrect" no se lee ni se valida (una fila del
catálogo que la traiga igual sigue andando, pero no cambia nada).

Los tokens con "_" se dejan tal cual, igual que en `lemmatize.py`: son las
etiquetas que agrega `clean_noise` ("etq_fecha", "etq_num",
"emoji_cara_sonriendo"), que tienen que llegar idénticas al modelo de
tópicos. Además, pasarlas por el corrector es caro: con distancia 2 la
cantidad de candidatos crece con el cuadrado del largo de la palabra.

Aviso operativo: `autocorrect` trae embebidos los datos de algunos idiomas
(inglés incluido) pero no todos. Para idiomas que no trae, los descarga la
primera vez desde una URL externa (IPFS / Dropbox) al instanciar `Speller`.
Si el contenedor de `orchestrators/processing` no tiene salida a internet (o
esos hosts están caídos, cosa que pasó al probarlo acá), instanciarlo para
"es" falla. Vale la pena confirmar esto en el entorno real antes de dejar
"autocorrect" como opción productiva para español; si falla, "spellchecker"
(pyspellchecker) no tiene esta dependencia porque sus diccionarios vienen
empaquetados con la librería.
"""

import re
from functools import lru_cache

from . import step

_TOKEN_RE = re.compile(r"\w+", re.UNICODE)

_VALID_LIBRARIES = ("spellchecker", "autocorrect")

_VALID_DISTANCES = (1, 2)


def _is_label(token: str) -> bool:
    """Etiqueta de `clean_noise`, que no se corrige (ver docstring)."""
    return "_" in token


@lru_cache(maxsize=None)
def _get_corrector(library: str, language: str, distance: int | None):
    """Devuelve una función `word: str -> str`, ya con el diccionario de la
    librería elegida cargado. Cacheada por (library, language, distance):
    instanciar `SpellChecker` o `Speller` es lo caro acá, no corregir una
    palabra. `distance` es `None` con "autocorrect", que no la usa.
    """
    if library == "spellchecker":
        from spellchecker import SpellChecker

        corrector = SpellChecker(language=language, distance=distance)

        def _correct(word: str) -> str:
            suggestion = corrector.correction(word)
            return word if suggestion is None else suggestion

        return _correct

    if library == "autocorrect":
        from autocorrect import Speller

        # Speller es invocable directamente: speller("qeu") -> "que".
        return Speller(lang=language)

    raise ValueError(
        f"normalize_orthography no reconoce la librería '{library}'. "
        f"Opciones válidas: {', '.join(_VALID_LIBRARIES)}."
    )


def _with_same_casing(original: str, corrected: str) -> str:
    """Aplica a `corrected` el patrón de mayúsculas de `original`, porque
    ambas librerías trabajan mejor recibiendo la palabra en minúsculas y acá
    no queremos perder "Montevideo" -> "montevideo" en el camino.
    """
    if len(original) > 1 and original.isupper():
        return corrected.upper()
    if original[:1].isupper():
        return corrected[:1].upper() + corrected[1:]
    return corrected


@step("normalize_orthography")
def execute(text: str, params: dict) -> str:
    library = params.get("libreria")
    if library not in _VALID_LIBRARIES:
        raise ValueError(
            "normalize_orthography necesita 'libreria' en params_p, con "
            f"valor 'spellchecker' o 'autocorrect'. Recibido: {library!r}."
        )

    language = params.get("idioma", "es")
    distance = None
    if library == "spellchecker":
        distance = params.get("distancia", 2)
        if distance not in _VALID_DISTANCES:
            raise ValueError(
                "normalize_orthography acepta 'distancia' 1 o 2 en params_p "
                f"(sólo con 'spellchecker'). Recibido: {distance!r}."
            )
    correct = _get_corrector(library, language, distance)

    def _correct_match(match: re.Match) -> str:
        word = match.group(0)
        if word.isdigit() or _is_label(word):
            return word
        corrected = correct(word.lower())
        return _with_same_casing(word, corrected)

    return _TOKEN_RE.sub(_correct_match, text)
