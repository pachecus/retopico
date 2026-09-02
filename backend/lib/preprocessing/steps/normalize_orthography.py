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
diccionario entero al instanciarse, por eso `_obtener_corrector` cachea la
instancia por (libreria, idioma) con `lru_cache` en vez de crear una por
mensaje — importa en un backfill de millones de filas.

Aviso operativo: `autocorrect` trae embebidos los datos de algunos idiomas
(inglés incluido) pero no todos — para idiomas que no trae, los descarga la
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

from . import paso

_TOKEN_RE = re.compile(r"\w+", re.UNICODE)

_LIBRERIAS_VALIDAS = ("spellchecker", "autocorrect")


@lru_cache(maxsize=None)
def _obtener_corrector(libreria: str, idioma: str):
    """Devuelve una función `palabra: str -> str`, ya con el diccionario de
    la librería elegida cargado. Cacheada por (libreria, idioma): instanciar
    `SpellChecker` o `Speller` es lo caro acá, no corregir una palabra.
    """
    if libreria == "spellchecker":
        from spellchecker import SpellChecker

        corrector = SpellChecker(language=idioma)

        def _corregir(palabra: str) -> str:
            sugerencia = corrector.correction(palabra)
            return palabra if sugerencia is None else sugerencia

        return _corregir

    if libreria == "autocorrect":
        from autocorrect import Speller

        # Speller es invocable directamente: speller("qeu") -> "que".
        return Speller(lang=idioma)

    raise ValueError(
        f"normalize_orthography no reconoce la librería '{libreria}'. "
        f"Opciones válidas: {', '.join(_LIBRERIAS_VALIDAS)}."
    )


def _con_mismo_casing(original: str, corregida: str) -> str:
    """Aplica a `corregida` el patrón de mayúsculas de `original`, porque
    ambas librerías trabajan mejor recibiendo la palabra en minúsculas y acá
    no queremos perder "Montevideo" -> "montevideo" en el camino.
    """
    if len(original) > 1 and original.isupper():
        return corregida.upper()
    if original[:1].isupper():
        return corregida[:1].upper() + corregida[1:]
    return corregida


@paso("normalize_orthography")
def ejecutar(texto: str, params: dict) -> str:
    libreria = params.get("libreria")
    if libreria not in _LIBRERIAS_VALIDAS:
        raise ValueError(
            "normalize_orthography necesita 'libreria' en params_p, con "
            f"valor 'spellchecker' o 'autocorrect'. Recibido: {libreria!r}."
        )

    idioma = params.get("idioma", "es")
    corregir = _obtener_corrector(libreria, idioma)

    def _corregir_match(match: re.Match) -> str:
        palabra = match.group(0)
        if palabra.isdigit():
            return palabra
        corregida = corregir(palabra.lower())
        return _con_mismo_casing(palabra, corregida)

    return _TOKEN_RE.sub(_corregir_match, texto)
