"""Paso que lematiza el texto (cada palabra a su forma de diccionario:
"corriendo" -> "correr", "casas" -> "casa") con `simplemma`.

`params_p` tiene que decir la librería explícitamente (mismo criterio que
`normalize_orthography.py`), aunque hoy haya una sola:

    {"modulo": "lemmatize", "libreria": "simplemma", "idioma": "es"}

- "simplemma" -> `import simplemma`. Lematiza palabra por palabra con
  diccionarios de reglas, sin descargar ni cargar un modelo de lenguaje. A
  cambio no usa el contexto de la oración, así que en casos ambiguos puede
  equivocarse.

Antes también se podía elegir "spacy" o "stanza". Se sacaron para no cargar
el preprocesamiento con dependencias pesadas (stanza depende de torch) ni con
modelos que hay que descargar aparte. `libreria` se mantiene para que las
filas del catálogo con `"simplemma"` sigan andando sin cambios; si una fila
vieja pide "spacy" o "stanza", el paso falla con un mensaje claro en la
prueba de arranque.

`idioma` es el código de dos letras que espera simplemma ("es", "en", ...);
default "es" porque el resto del pipeline (stopwords, diccionario de Uruguay)
ya asume ese caso de uso principal.

La tabla de reglas de simplemma se carga en el primer uso; `_get_lemmatizer`
cachea la función resultante por (library, language) con `lru_cache` para no
rearmarla en cada mensaje.

Los tokens con "_" se dejan tal cual: son las etiquetas que agrega
`clean_noise` ("etq_fecha", "etq_num", "emoji_cara_sonriendo"), que tienen
que llegar idénticas al modelo de tópicos. Un "_" escrito en el mensaje
original no llega hasta acá si `clean_noise` corrió con `quitar_puntuacion`.
"""

import re
from functools import lru_cache

from . import step

_TOKEN_RE = re.compile(r"\w+", re.UNICODE)

_VALID_LIBRARIES = ("simplemma",)


def _is_label(token: str) -> bool:
    """Etiqueta de `clean_noise`, que no se lematiza (ver docstring)."""
    return "_" in token


@lru_cache(maxsize=None)
def _get_lemmatizer(library: str, language: str):
    """Devuelve una función `text: str -> str` que lematiza cada palabra y
    deja el resto del texto (espacios, etiquetas) como estaba.
    """
    if library == "simplemma":
        import simplemma

        def _lemmatize(text: str) -> str:
            def _lemmatize_token(match: re.Match) -> str:
                word = match.group(0)
                if _is_label(word):
                    return word
                return simplemma.lemmatize(word, lang=language)
            return _TOKEN_RE.sub(_lemmatize_token, text)

        return _lemmatize

    raise ValueError(
        f"lemmatize no reconoce la librería '{library}'. "
        f"Opciones válidas: {', '.join(_VALID_LIBRARIES)}."
    )


@step("lemmatize")
def execute(text: str, params: dict) -> str:
    library = params.get("libreria")
    if library not in _VALID_LIBRARIES:
        raise ValueError(
            "lemmatize necesita 'libreria' en params_p, con valor 'simplemma' "
            f"(spaCy y stanza ya no están disponibles). Recibido: {library!r}."
        )

    language = params.get("idioma", "es")
    lemmatize_text = _get_lemmatizer(library, language)
    return lemmatize_text(text)
