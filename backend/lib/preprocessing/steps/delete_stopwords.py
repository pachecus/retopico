"""Paso que saca stopwords, leyendo la lista desde `lib/preprocessing/hardware/`.

El archivo a usar es parte de `params` (no está hardcodeado acá) porque hoy
`hardware/` ya tiene más de una lista (`spanish.txt`, `english.txt`) y el
paso no tiene forma de saber por sí solo con qué idioma está corriendo un
pipeline dado. `params_p` para este módulo se ve así:

    {"modulo": "delete_stopwords", "archivo": "spanish.txt"}

Sólo se acepta el nombre del archivo, no una ruta (`Path(archivo).name`
descarta cualquier `/` o `..` que venga en `params_p`): la carpeta de donde se
lee está fija a `hardware/`, un `params_p` no debería poder hacer leer
cualquier archivo del filesystem.

El archivo se lee una sola vez por proceso y se cachea en memoria
(`_cargar_stopwords` con `lru_cache`): en un backfill de millones de mensajes
esto corre una vez por mensaje, y volver a abrir y parsear el mismo .txt en
cada llamada sería puro desperdicio.
"""

import re
from functools import lru_cache
from pathlib import Path

from . import paso

_HARDWARE_DIR = Path(__file__).resolve().parent.parent / "hardware"

# \w+ alcanza para separar palabras de espacios/puntuación sin necesitar un
# tokenizador de verdad; este paso no necesita entender la gramática del
# texto, sólo levantar y sacar tokens sueltos.
_TOKEN_RE = re.compile(r"\w+", re.UNICODE)
_ESPACIOS_RE = re.compile(r"\s+")


@lru_cache(maxsize=None)
def _cargar_stopwords(archivo: str) -> frozenset[str]:
    """Lee `hardware/<archivo>` (una palabra por línea) a un set en minúsculas.

    Cacheada por nombre de archivo: distintos pipelines pueden apuntar al
    mismo archivo de stopwords sin que cada uno pague el costo de leerlo.
    """
    nombre = Path(archivo).name
    ruta = _HARDWARE_DIR / nombre

    if not ruta.is_file():
        disponibles = sorted(p.name for p in _HARDWARE_DIR.glob("*.txt"))
        raise FileNotFoundError(
            f"delete_stopwords: no se encontró '{nombre}' en {_HARDWARE_DIR}. "
            f"Archivos disponibles: {disponibles}."
        )

    with ruta.open(encoding="utf-8") as f:
        return frozenset(linea.strip().lower() for linea in f if linea.strip())


@paso("delete_stopwords")
def ejecutar(texto: str, params: dict) -> str:
    archivo = params.get("archivo")
    if not archivo:
        raise ValueError(
            "delete_stopwords necesita 'archivo' en params_p: el nombre del "
            "archivo de stopwords dentro de lib/preprocessing/hardware/ "
            "(por ejemplo 'spanish.txt' o 'english.txt')."
        )

    stopwords = _cargar_stopwords(archivo)

    def _filtrar(match: re.Match) -> str:
        palabra = match.group(0)
        return "" if palabra.lower() in stopwords else palabra

    sin_stopwords = _TOKEN_RE.sub(_filtrar, texto)
    # Sacar un token dentro de la frase deja el espacio o la puntuación que
    # lo rodeaba: "el perro, el gato" -> " perro,  gato". Se colapsa acá,
    # después de filtrar, no antes.
    return _ESPACIOS_RE.sub(" ", sin_stopwords).strip()
