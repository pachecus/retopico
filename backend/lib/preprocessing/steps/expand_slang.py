"""Paso que "descomprime" jergas y abreviaturas a su forma estándar
("xq" -> "porque", "tmb" -> "tambien"), leyendo el diccionario desde
`lib/preprocessing/hardware/`.

No hace falta ninguna librería nueva para esto: es exactamente el mismo
mecanismo que `delete_stopwords.py` (leer un archivo de `hardware/` una vez
por proceso, cachearlo, y recorrer el texto token por token con una regex
`\\w+`), cambiando sólo qué se hace con el token cuando aparece en la lista:
`delete_stopwords` lo saca, esto lo reemplaza por su expansión. Por eso el
archivo de datos es un CSV de dos columnas (`jerga,expansion`) en vez de una
palabra por línea como `spanish.txt`/`english.txt`.

`params_p` se ve así:

    {"modulo": "expand_slang", "archivo": "jergas_es.csv"}

Sólo se acepta el nombre del archivo, no una ruta (`Path(archivo).name`
descarta cualquier `/` o `..` que venga en `params_p`), igual que en
`delete_stopwords.py`: la carpeta de donde se lee está fija a `hardware/`.

El diccionario que se entrega en `hardware/jergas_es.csv` es un punto de
partida chico (jergas y abreviaturas comunes del español rioplatense:
mensajería, apócopes, lunfardo liviano); crece agregando filas al CSV, sin
tocar este archivo.

El archivo se lee una sola vez por proceso y se cachea en memoria
(`_load_slang_dict` con `lru_cache`), mismo motivo que en
`delete_stopwords.py`: esto corre una vez por mensaje en un backfill de
millones de filas.
"""

import csv
import re
from functools import lru_cache
from pathlib import Path

from . import step

_HARDWARE_DIR = Path(__file__).resolve().parent.parent / "hardware"

# \w+ alcanza para separar palabras de espacios/puntuación sin necesitar un
# tokenizador de verdad, igual que en delete_stopwords.py.
_TOKEN_RE = re.compile(r"\w+", re.UNICODE)
_WHITESPACE_RE = re.compile(r"\s+")


@lru_cache(maxsize=None)
def _load_slang_dict(file_name: str) -> dict[str, str]:
    """Lee `hardware/<file_name>` (CSV con columnas `jerga,expansion`) a un
    dict en minúsculas, `{jerga: expansion}`.

    Cacheada por nombre de archivo, mismo motivo que en
    `delete_stopwords._load_stopwords`.
    """
    name = Path(file_name).name
    path = _HARDWARE_DIR / name

    if not path.is_file():
        available_files = sorted(p.name for p in _HARDWARE_DIR.glob("*.csv"))
        raise FileNotFoundError(
            f"expand_slang: no se encontró '{name}' en {_HARDWARE_DIR}. "
            f"Archivos disponibles: {available_files}."
        )

    mapping: dict[str, str] = {}
    with path.open(encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        for row in reader:
            jerga = (row.get("jerga") or "").strip().lower()
            expansion = (row.get("expansion") or "").strip()
            if jerga and expansion:
                mapping[jerga] = expansion
    return mapping


def _with_same_casing(original: str, replacement: str) -> str:
    """Aplica a `replacement` el patrón de mayúsculas de `original`. Sólo
    tiene sentido para reemplazos de una sola palabra ("tmb" -> "tambien");
    si la expansión tiene varias palabras ("xq" -> "por que") se deja tal
    cual viene del diccionario, ya en minúsculas.
    """
    if " " in replacement:
        return replacement
    if len(original) > 1 and original.isupper():
        return replacement.upper()
    if original[:1].isupper():
        return replacement[:1].upper() + replacement[1:]
    return replacement


@step("expand_slang")
def execute(text: str, params: dict) -> str:
    file_name = params.get("archivo")
    if not file_name:
        raise ValueError(
            "expand_slang necesita 'archivo' en params_p: el nombre del "
            "archivo de jergas dentro de lib/preprocessing/hardware/ "
            "(por ejemplo 'jergas_es.csv')."
        )

    slang_dict = _load_slang_dict(file_name)

    def _expand_word(match: re.Match) -> str:
        word = match.group(0)
        replacement = slang_dict.get(word.lower())
        return word if replacement is None else _with_same_casing(word, replacement)

    expanded = _TOKEN_RE.sub(_expand_word, text)
    # Un reemplazo de varias palabras no cambia el espaciado alrededor (no
    # saca ni agrega tokens, sólo cambia el contenido), así que a diferencia
    # de delete_stopwords esto no debería dejar espacios dobles; se colapsa
    # igual por las dudas, si el CSV trae una expansión con espacios extra.
    return _WHITESPACE_RE.sub(" ", expanded).strip()
