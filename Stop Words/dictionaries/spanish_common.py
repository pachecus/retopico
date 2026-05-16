import re

WORDS: set[str] = {
    # Artículos
    "el", "la", "los", "las", "un", "una",
    # Pronombres
    "yo", "tu", "el", "ella", "me", "te", "se", "nos", "le", "lo",
    # Preposiciones
    "a", "de", "en", "con", "por", "para", "sin", "sobre",
    # Conjunciones
    "y", "o", "ni", "pero", "que", "si", "como",
    # Verbos auxiliares
    "es", "son", "fue", "ser", "estar", "hay", "ha", "han",
    # Adverbios
    "no", "si", "ya", "mas", "muy", "bien", "aqui", "aca", "tambien",
}

_pattern_str = r"\b(" + "|".join(re.escape(w) for w in sorted(WORDS, key=len, reverse=True)) + r")\b"
PATTERN: re.Pattern = re.compile(_pattern_str)
