"""Detección de idioma, compartida por las redes.

Vive al mismo nivel que `base.py` y `registro.py`, y no adentro de una red, por
el mismo motivo que ellos: no es de ninguna en particular.

El modelo se carga la primera vez que se llama a `detectar()` y queda cacheado.
Cargarlo al importar haría que las otras cinco redes —que todavía no detectan
idioma— paguen ~100 ms y unos MB de RAM al importar `lib.collectors`, sin usarlo.

Si `py3langid` no está instalado, `detectar()` devuelve `(None, None)` en vez de
reventar: el idioma es metadata secundaria y una corrida de recolección no se cae
por eso. `disponible()` permite avisarlo una vez en el log en lugar de
descubrirlo por un campo vacío en la base.
"""

_CLASIFICADOR = None
_CARGADO = False
_ERROR_CARGA: Exception | None = None


def _clasificador():
    """Carga perezosa y cacheada del modelo de py3langid."""
    global _CLASIFICADOR, _CARGADO, _ERROR_CARGA
    if _CARGADO:
        return _CLASIFICADOR

    _CARGADO = True
    try:
        from py3langid.langid import LanguageIdentifier, MODEL_FILE

        # norm_probs=True para que classify() devuelva la probabilidad
        # normalizada (0.0-1.0) en vez del score log-likelihood crudo.
        _CLASIFICADOR = LanguageIdentifier.from_model_file(MODEL_FILE, norm_probs=True)

        # Opcional: restringir el set de idiomas candidatos a los relevantes
        # para nuestros datos mejora precisión y velocidad. Si se activa acá,
        # activarlo también en `detectLanguage.py`, o el histórico y lo nuevo
        # quedan clasificados con criterios distintos.
        # _CLASIFICADOR.set_languages(["es", "ca", "gl", "pt", "en"])
    except Exception as e:  # ImportError o modelo ilegible
        _ERROR_CARGA = e
        _CLASIFICADOR = None
    return _CLASIFICADOR


def disponible() -> tuple[bool, str | None]:
    """`(hay clasificador, motivo si no)`. Para loguearlo una sola vez."""
    clf = _clasificador()
    return clf is not None, None if clf is not None else str(_ERROR_CARGA)


def detectar(texto: str) -> tuple[str | None, float | None]:
    """Idioma y probabilidad de un texto.

    Mismo comportamiento que `detect_language()` de `detectLanguage.py`: texto
    vacío, clasificador no disponible o clasificador que falla → `(None, None)`.
    Nunca se inventa un idioma: un NULL explícito en la base es información
    ("no se pudo"), un idioma inventado es ruido que después nadie distingue.

    Un `(None, None)` no es un problema a resolver acá: la fila queda con
    `language_m IS NULL` y la levanta la próxima corrida de `detectLanguage.py`,
    que es justo lo que ese script busca.
    """
    if not texto or not texto.strip():
        return None, None

    clf = _clasificador()
    if clf is None:
        return None, None

    try:
        idioma, probabilidad = clf.classify(texto)
        return idioma, float(probabilidad)
    except Exception:
        return None, None
