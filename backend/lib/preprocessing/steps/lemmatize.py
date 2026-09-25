"""Paso que lematiza el texto (cada palabra a su forma de diccionario:
"corriendo" -> "correr", "casas" -> "casa"), con tres librerías a elegir.

`params_p` tiene que decir cuál usar explícitamente, no hay default implícito
(mismo criterio que `normalize_orthography.py`):

    {"modulo": "lemmatize", "libreria": "spacy", "idioma": "es"}
    {"modulo": "lemmatize", "libreria": "simplemma", "idioma": "es"}
    {"modulo": "lemmatize", "libreria": "stanza", "idioma": "es"}

- "spacy" -> `import spacy`. Necesita el modelo descargado aparte
  (`python -m spacy download es_core_news_sm`); el nombre del modelo es
  configurable con `modelo_spacy` (default `"es_core_news_sm"`, el más
  liviano de la familia `es_core_news_*`). Se carga con el parser y el NER
  desactivados (`disable=["parser", "ner"]`): este paso sólo necesita el
  lematizador, y esos dos componentes son la parte más lenta del pipeline de
  spaCy.
- "simplemma" -> `import simplemma`. Lematiza palabra por palabra sin
  necesidad de descargar ni cargar un modelo de lenguaje completo (usa
  diccionarios de reglas, mucho más liviano que spaCy o stanza); a cambio no
  usa contexto de la oración, así que en casos ambiguos puede lematizar peor
  que las otras dos opciones.
- "stanza" -> `import stanza`. Igual que spaCy en precisión (usa contexto),
  pero además de instanciar el pipeline (que ya es lento) descarga el modelo
  del idioma desde internet la primera vez que se usa
  (`stanza.download(idioma)`). Si el contenedor de `orchestrators/processing`
  no tiene salida a internet, esa descarga falla (mismo tipo de problema que
  `autocorrect` en `normalize_orthography.py` y `demoji` en `clean_noise.py`)
  y hay que hacerla antes, en tiempo de build de la imagen, para que el
  paso funcione en producción.

`idioma` es el código de dos letras que cada librería espera ("es", "en",
...); default "es" porque el resto del pipeline (stopwords, diccionario de
Uruguay) ya asume ese caso de uso principal.

Cada librería carga algo pesado al instanciarse (el modelo de spaCy/stanza, o
la tabla de reglas de simplemma), por eso `_get_lemmatizer` cachea la función
resultante por (library, language, modelo_spacy) con `lru_cache` en vez de
reinstanciar en cada mensaje: importa en un backfill de millones de filas.

Los tokens con "_" se dejan tal cual, con las tres librerías: son las
etiquetas que agrega `clean_noise` ("etq_fecha", "etq_num",
"emoji_cara_sonriendo"), que tienen que llegar idénticas al modelo de
tópicos. Sin esto spaCy las trata como palabras y las "lematiza"
("etq_hora" -> "etq_horo"). Un "_" escrito en el mensaje original no llega
hasta acá si `clean_noise` corrió con `quitar_puntuacion`.
"""

import re
from functools import lru_cache

from . import step

_TOKEN_RE = re.compile(r"\w+", re.UNICODE)

_VALID_LIBRARIES = ("spacy", "simplemma", "stanza")


def _is_label(token: str) -> bool:
    """Etiqueta de `clean_noise`, que no se lematiza (ver docstring)."""
    return "_" in token


@lru_cache(maxsize=None)
def _get_lemmatizer(library: str, language: str, spacy_model: str):
    """Devuelve una función `text: str -> str` que recibe el texto completo
    y devuelve las palabras lematizadas, separadas por un solo espacio.
    """
    if library == "spacy":
        import spacy

        nlp = spacy.load(spacy_model, disable=["parser", "ner"])

        def _lemmatize(text: str) -> str:
            doc = nlp(text)
            return " ".join(
                token.text if _is_label(token.text) else token.lemma_
                for token in doc
                if not token.is_space
            )

        return _lemmatize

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

    if library == "stanza":
        import stanza

        try:
            pipeline = stanza.Pipeline(
                lang=language,
                processors="tokenize,mwt,pos,lemma",
                download_method=stanza.DownloadMethod.REUSE_RESOURCES,
            )
        except Exception:
            # El modelo no está descargado todavía: se intenta una vez la
            # descarga (requiere salida a internet, ver docstring del
            # módulo) y se reintenta la carga del pipeline.
            stanza.download(language)
            pipeline = stanza.Pipeline(
                lang=language,
                processors="tokenize,mwt,pos,lemma",
                download_method=stanza.DownloadMethod.REUSE_RESOURCES,
            )

        def _lemmatize(text: str) -> str:
            doc = pipeline(text)
            return " ".join(
                word.text if _is_label(word.text) else (word.lemma or word.text)
                for sentence in doc.sentences
                for word in sentence.words
            )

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
            "lemmatize necesita 'libreria' en params_p, con valor "
            f"'spacy', 'simplemma' o 'stanza'. Recibido: {library!r}."
        )

    language = params.get("idioma", "es")
    spacy_model = params.get("modelo_spacy", "es_core_news_sm")
    lemmatize_text = _get_lemmatizer(library, language, spacy_model)
    return lemmatize_text(text)
