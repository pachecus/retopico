"""Paso identidad: TODAVÍA NO IMPLEMENTADO a propósito.

La idea es filtrar palabras que no estén en un diccionario de referencia —
candidato natural: `hardware/El Diccionario del Espanol del Uruguay.csv`,
igual que `delete_stopwords` usa `spanish.txt`/`english.txt` de la misma
carpeta. Queda pendiente para una iteración aparte (hay que decidir contra
qué columna del CSV matchear, qué hacer con las palabras que no están en
"Word" pero sí en "Palabra Raiz", etc.) y no se implementa acá.

Mientras tanto se deja como identidad — no limpia nada — por lo mismo que
`identity.py`: sirve para probar el mecanismo de encadenado (registro,
dispatch, pipeline) sin bloquear el resto del pipeline a que esto exista.

`params` se recibe pero no se usa: se acepta igual porque todo paso tiene que
aceptarlo, ya que el pipeline no sabe de antemano cuáles lo necesitan.
"""

from . import paso


@paso("dictionary_filter")
def ejecutar(texto: str, params: dict) -> str:
    return texto
