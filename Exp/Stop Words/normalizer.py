import re
import unicodedata


def normalize(text: str) -> str:
    """
    Pipeline de normalización para texto informal de redes sociales.
    Orden: lowercase → unicode → repeticiones → espacios.
    """
    text = text.lower()
    text = _remove_accents(text)
    text = _collapse_repeated_chars(text)
    text = _collapse_whitespace(text)
    return text.strip()

# Saca tildes, ñoquis, etc...
def _remove_accents(text: str) -> str:
    nfd = unicodedata.normalize("NFD", text)
    return "".join(c for c in nfd if unicodedata.category(c) != "Mn")


def _collapse_repeated_chars(text: str) -> str:
    # Consonantes: colapsa repeticiones a 1 (jjjaja → jaja)
    # Vocales: colapsa repeticiones a 1 (loooco → loco, boludoooo → boludo)
    single_only = r"([bcdfghjklmnpqrstvwxyz])\1{2,}"
    text = re.sub(single_only, r"\1", text)

    vowel_repeat = r"([aeiou])\1{2,}"
    text = re.sub(vowel_repeat, r"\1", text)

    return text


def _collapse_whitespace(text: str) -> str:
    return re.sub(r"\s+", " ", text)
