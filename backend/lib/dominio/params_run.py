"""Las claves de `params_r`, el JSON con el que se crea un run.

Todas son opcionales. Las funciones reciben el diccionario (`params_de(run)`) y
devuelven el valor tal como está guardado, o None si la clave no está: lo que
significa cada uno lo resuelve quien lo usa.
"""

FECHA_INICIO = "fecha_inicio"   # 'YYYY-MM-DD': primer día de mensajes que entra
FECHA_FIN = "fecha_fin"         # 'YYYY-MM-DD': último día de mensajes que entra
IDIOMAS = "idiomas"             # lista de idiomas que entran
PROB_MIN = "prob_min"           # confianza mínima de la detección de idioma
PROB_MAX = "prob_max"           # confianza máxima de la detección de idioma
FOROS = "foros"                 # lista de `id_f` que entran; sin la clave, todos
CLUSTER = "cluster"             # true si el run se ejecuta en el cluster
SERIE = "serie"                 # a qué serie de Evolución pertenece y qué ventana es


def params_de(run) -> dict:
    """El `params_r` del run, o un diccionario vacío si no tiene."""
    return run.params_r or {}


def fecha_inicio(params: dict):
    return params.get(FECHA_INICIO)


def fecha_fin(params: dict):
    return params.get(FECHA_FIN)


def idiomas(params: dict):
    return params.get(IDIOMAS)


def prob_min(params: dict):
    return params.get(PROB_MIN)


def prob_max(params: dict):
    return params.get(PROB_MAX)


def tiene_foros(params: dict) -> bool:
    """Si el run elige foros. No es lo mismo que una lista vacía: sin la clave
    entran todos."""
    return FOROS in params


def foros(params: dict):
    return params.get(FOROS)


def es_de_cluster(params: dict) -> bool:
    return bool(params.get(CLUSTER))


def serie(params: dict):
    return params.get(SERIE)
