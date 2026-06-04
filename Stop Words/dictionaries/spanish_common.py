import re
from pathlib import Path

CORRECT_DIR = Path(__file__).parent
TXT_PATH = CORRECT_DIR / "spanish.txt"

def cargar_palabras() -> set[str]:
    try:
        with open(TXT_PATH, "r", encoding="utf-8") as file:
            #return set()
            return {line.strip() for line in file if line.strip()}
    except FileNotFoundError:
        print("¡Error! No se encontró el archivo spanish.txt")
        return set()

# Tu variable ahora se llena desde el archivo
WORDS = cargar_palabras()
# WORDS: set[str] = {
#     # Artículos
#     "el", "la", "los", "las", "un", "una",
#     # Pronombres
#     "yo", "tu", "el", "ella", "me", "te", "se", "nos", "le", "lo",
#     # Preposiciones
#     "a", "de", "en", "con", "por", "para", "sin", "sobre",
#     # Conjunciones
#     "y", "o", "ni", "pero", "que", "si", "como",
#     # Verbos auxiliares
#     "es", "son", "fue", "ser", "estar", "hay", "ha", "han",
#     # Adverbios
#     "no", "si", "ya", "mas", "muy", "bien", "aqui", "aca", "tambien",
# }

_pattern_str = r"\b(" + "|".join(re.escape(w) for w in sorted(WORDS, key=len, reverse=True)) + r")\b"
PATTERN: re.Pattern = re.compile(_pattern_str)
