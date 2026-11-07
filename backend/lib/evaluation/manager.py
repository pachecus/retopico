"""
Gestor de evaluaciones: busca el método, lo corre y le da forma al resultado.

Es lo único que el orquestador llama de esta librería. No toca la base: recibe
un `EvaluationInput` ya armado y devuelve el dict que va a `results_ev`.

Forma de `results_ev` (versión 4):

    {
      "version": 4,
      "method": "topic_diversity",
      "params": {"top_n": 10},
      "date": "2026-09-25T14:30:00-03:00",
      "global": {...},
      "per_topic": {"<id_dt>": {...}},
      "detail": {...}
    }

Si la evaluación falla, en vez de `global`/`per_topic`/`detail` va `error`
con el motivo (ver `error_result`), para que la página pueda mostrarlo sin ir
a buscar el log.
"""

import json
from datetime import datetime

from .input import EvaluationInput
from .methods import get

# Se sube cuando cambia la forma del sobre o el criterio con que se calcula,
# para poder leer lo ya guardado y saber qué resultados son comparables.
# 2: textos y palabras se comparan en minúsculas, y el grupo sin tópico queda
#    afuera de los valores globales. Un resultado en versión 1 de un run con
#    mayúsculas en sus textos (BERTopic) o con grupo sin tópico no es
#    comparable con uno en versión 2: hay que recalcularlo.
# 3: las palabras clave de varias palabras se separan ("frente amplio" →
#    "frente", "amplio"), y el top-N cuenta palabras sueltas. Cambia los
#    resultados de los runs de LLM, que escriben frases; en los demás modelos
#    sólo puede cambiar si un tópico trae una palabra repetida. Además,
#    `assignment_coverage` suma `lift_max` y `lift_normalized`, y un tópico
#    con `keywords_dt` vacío queda sin palabras en vez de sacarlas del nombre.
# 4: sólo `assignment_coverage`. Los outliers se reconocen por su marca aunque
#    no tengan palabras (el -1 de ETM, LDA y GSDMM), así que sus mensajes
#    vuelven a la base y al techo. Un tópico real sin palabras, o cuyas
#    palabras no usa ningún mensaje, cuenta con lift 1 y normalizado 0 en vez
#    de quedar afuera del global. `messages_outlier` pasa de `detail` a
#    `global`. Los demás métodos dan lo mismo que en la 3.
RESULTS_VERSION = 4


class InvalidResult(ValueError):
    """Un método devolvió algo que no respeta el contrato."""


def _now() -> str:
    # astimezone() toma la zona del contenedor (America/Montevideo), así la
    # fecha queda con su offset y no ambigua.
    return datetime.now().astimezone().isoformat(timespec="seconds")


def requirements(key: str) -> frozenset[str]:
    """Qué campos de `EvaluationInput` hay que cargar para este método."""
    return get(key).requires


def _validate(key: str, output) -> None:
    if not isinstance(output, dict):
        raise InvalidResult(f"'{key}' devolvió {type(output).__name__}, no un dict")
    if not isinstance(output.get("global"), dict):
        raise InvalidResult(f"'{key}' no devolvió 'global' como dict")
    for optional in ("per_topic", "detail"):
        if optional in output and not isinstance(output[optional], dict):
            raise InvalidResult(f"'{key}' devolvió '{optional}' y no es un dict")


def evaluate(key: str, data: EvaluationInput) -> dict:
    """Corre el método `key` sobre `data` y devuelve el resultado listo para
    guardar en `results_ev`. **Lanza** si el método falla o devuelve algo
    fuera de contrato."""
    method = get(key)
    output = method.func(data, dict(method.params))
    _validate(key, output)

    result = {
        "version": RESULTS_VERSION,
        "method": method.key,
        "params": method.params,
        "date": _now(),
        "global": output["global"],
        # Claves como string ya acá: en JSON lo van a ser igual, y así el
        # dict en memoria es idéntico al que se lee de la base.
        "per_topic": {str(k): v for k, v in output.get("per_topic", {}).items()},
        "detail": output.get("detail", {}),
    }

    # Falla ahora y no en el INSERT: un NaN o un objeto no serializable
    # dejaría la evaluación en ERROR con un mensaje de la base, mucho menos
    # claro que este. `allow_nan=False` porque NaN no es JSON válido para
    # MariaDB.
    try:
        json.dumps(result, allow_nan=False)
    except (TypeError, ValueError) as e:
        raise InvalidResult(f"'{key}' devolvió algo que no se puede guardar como JSON: {e}") from e
    return result


def error_result(key: str, error: str) -> dict:
    """El `results_ev` de una evaluación que falló."""
    return {
        "version": RESULTS_VERSION,
        "method": key,
        "date": _now(),
        "error": error,
    }
