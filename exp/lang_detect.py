"""Paso de detección de idioma: no transforma el texto, lo anota.

Usa `py3langid` (fork mantenido de langid.py) como único motor para
estimar el idioma del texto y la probabilidad asociada a esa predicción.

Igual que `identity`, respeta la firma `(text: str, params: dict) -> str`
del pipeline y no modifica el texto. La diferencia es que escribe el
resultado de la detección directamente en `params`, ya que `params` se pasa
por referencia entre pasos y sirve como bolsa de metadata compartida:

    params['language']         -> código de idioma detectado (ej. 'es', 'en')
    params['probability']      -> probabilidad del idioma top (0.0 a 1.0)
    params['is_reliable']      -> bool, probability >= RELIABILITY_THRESHOLD
    params['top_languages']    -> lista de (idioma, probabilidad) de los N
                                   idiomas más probables detectados en el texto
    params['language_engine']  -> 'py3langid' si se pudo detectar, None si
                                   el clasificador no está disponible o falló
                                   (útil para debug/stats)

`params` puede recibir la clave opcional 'num_langs' (int, default 1) para
pedir más de un idioma candidato.

`is_reliable` acá es un umbral propio (RELIABILITY_THRESHOLD) sobre la
probabilidad del idioma top; es una heurística, no una garantía: para
texto muy corto o ambiguo, ajustá el umbral según lo que observes en tus
datos.
"""

from . import step

RELIABILITY_THRESHOLD = 0.5

try:
    from py3langid.langid import LanguageIdentifier, MODEL_FILE

    # norm_probs=True hace que .rank()/.classify() devuelvan probabilidades
    # normalizadas (0.0-1.0) en vez del score log-likelihood crudo que usa
    # py3langid por default.
    _PY3LANGID = LanguageIdentifier.from_model_file(MODEL_FILE, norm_probs=True)

    # Opcional: restringir el set de idiomas candidatos a los relevantes
    # para nuestros datos mejora precisión y velocidad (ver README). Ej.:
    # _PY3LANGID.set_languages(["es", "ca", "gl", "pt", "en"])
except Exception:
    _PY3LANGID = None


def _detect_with_py3langid(text: str, num_langs: int):
    if _PY3LANGID is None:
        raise RuntimeError("py3langid no está disponible")
    ranked = _PY3LANGID.rank(text)[:num_langs]
    return [(lang, float(prob)) for lang, prob in ranked]


def _detect_top_languages(text: str, num_langs: int):
    """Devuelve (top_langs, engine) usando py3langid.

    engine es 'py3langid' si se obtuvo algún resultado, o None si el
    clasificador no está disponible o no logró detectar nada.
    """
    try:
        top_langs = _detect_with_py3langid(text, num_langs)
        if top_langs:
            return top_langs, "py3langid"
    except Exception:
        pass

    return [], None


@step("lang_detect")
def execute(text: str, params: dict) -> str:
    num_langs = params.get("num_langs", 1)

    if not text or not text.strip():
        params["language"] = None
        params["probability"] = 0.0
        params["is_reliable"] = False
        params["top_languages"] = []
        params["language_engine"] = None
        return text

    top_langs, engine = _detect_top_languages(text, num_langs)

    if not top_langs:
        params["language"] = None
        params["probability"] = 0.0
        params["is_reliable"] = False
        params["top_languages"] = []
        params["language_engine"] = None
        return text

    best_language, best_probability = top_langs[0]
    params["language"] = best_language
    params["probability"] = best_probability
    params["is_reliable"] = best_probability >= RELIABILITY_THRESHOLD
    params["top_languages"] = top_langs
    params["language_engine"] = engine

    return text


def detect(text: str, num_langs: int = 1):
    """Helper standalone, fuera del pipeline, para uso directo.

    Devuelve una lista de tuplas (idioma, probabilidad), ordenada de mayor
    a menor probabilidad, usando py3langid. Útil para probar o depurar sin
    tener que armar un dict de `params` y un pipeline completo.
    """
    if not text or not text.strip():
        return []

    top_langs, _engine = _detect_top_languages(text, num_langs)
    return top_langs