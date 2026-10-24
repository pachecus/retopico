"""
Registro de métodos de evaluación.

Mismo esquema que `lib/preprocessing/steps`: cada método es una función pura
`(data: EvaluationInput, params: dict) -> dict` que se registra con
`@method("clave")`. La clave es `name_em` de la tabla `evaluation_method`.

Un método devuelve sólo sus números:

    {"global": {...}, "per_topic": {id_dt: {...}}, "detail": {...}}

`per_topic` y `detail` son opcionales. El sobre (versión, fecha, parámetros)
lo pone `manager.evaluate`, no el método.

Variantes: `evaluation_method` no tiene columna de parámetros, así que cada
variante es una clave propia con sus parámetros fijos en el código. La misma
función se puede registrar varias veces apilando decoradores:

    @method("topic_diversity", requires={"topics"}, params={"top_n": 10})
    @method("topic_diversity_top20", requires={"topics"}, params={"top_n": 20})
    def topic_diversity(data, params): ...
"""

from dataclasses import dataclass
from typing import Any, Callable

from ..input import INPUT_FIELDS, EvaluationInput

MethodFunc = Callable[[EvaluationInput, dict], dict]


class MethodNotRegistered(Exception):
    """No hay implementación para ese `name_em`."""


@dataclass(frozen=True)
class Method:
    key: str
    func: MethodFunc
    requires: frozenset[str]
    params: dict[str, Any]


_REGISTRY: dict[str, Method] = {}


def _normalize(key: str) -> str:
    return key.strip().lower()


def method(key: str, requires: set[str], params: dict[str, Any] | None = None):
    """Decorador: registra una función como el método `key`.

    Falla en el import si la clave ya existe o si `requires` pide un campo
    que `EvaluationInput` no tiene.
    """
    normalized = _normalize(key)
    unknown = set(requires) - INPUT_FIELDS
    if unknown:
        raise ValueError(
            f"El método '{key}' pide campos que no existen: {sorted(unknown)}. "
            f"Disponibles: {sorted(INPUT_FIELDS)}"
        )

    def _register(func: MethodFunc) -> MethodFunc:
        if normalized in _REGISTRY:
            raise ValueError(f"Ya hay un método registrado con la clave '{key}'")
        _REGISTRY[normalized] = Method(
            key=normalized,
            func=func,
            requires=frozenset(requires),
            params=dict(params or {}),
        )
        return func
    return _register


def get(key: str) -> Method:
    """El método registrado para un `name_em`. **Lanza** si no hay ninguno:
    así la evaluación cierra en ERROR y se ve, en vez de darse por terminada
    sin haber corrido."""
    try:
        return _REGISTRY[_normalize(key)]
    except KeyError:
        registered = ", ".join(sorted(_REGISTRY)) or "ninguno"
        raise MethodNotRegistered(
            f"No hay implementación para el método de evaluación {key!r}. "
            f"Registrados: {registered}"
        ) from None


def available() -> list[str]:
    """Claves registradas, para un log o un chequeo de arranque."""
    return sorted(_REGISTRY)


# Importar cada módulo es lo que lo registra: el decorador corre por efecto
# secundario del import. Un método nuevo en un archivo aparte tiene que sumar
# su import acá, o el registro no lo ve nunca.
from . import assignment_coverage  # noqa: E402,F401
from . import coherence  # noqa: E402,F401
from . import source_flow  # noqa: E402,F401
from . import topic_diversity  # noqa: E402,F401
from . import topic_embedding  # noqa: E402,F401
from . import topic_similarity  # noqa: E402,F401
