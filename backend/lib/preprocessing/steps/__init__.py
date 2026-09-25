"""Registro de pasos de preprocesamiento.

Cada paso es una función con la firma `(text: str, params: dict) -> str`:
misma entrada, misma salida. Esa simetría permite encadenarlos sin que un
paso necesite saber qué vino antes o qué viene después. El pipeline completo
también termina teniendo esa firma; por eso el resultado de un paso identidad
ya deja claro el patrón, antes de escribir nada que limpie texto de verdad.

La clave con la que un paso se registra acá NO es `name_p` (el nombre que se
ve en el catálogo desde el frontend, y que un usuario puede editar). Es un
identificador de código, fijo, que `params_p` referencia con la clave
"modulo". Esto permite que:

- Un módulo del catálogo se pueda renombrar sin romper el dispatch.
- Dos filas de `preprocessing` con distinta `version_p` apunten al mismo
  módulo de código si lo que cambió fue la configuración (otra lista de
  stopwords, otro `params_p`) y no la lógica.
- Si `params_p` no trae "modulo", sea un error de configuración del
  catálogo, no algo que el código deba adivinar.
"""

from collections.abc import Callable

Step = Callable[[str, dict], str]

_REGISTRY: dict[str, Step] = {}


def step(key: str):
    """Decorador: registra una función como el paso `key`.

    Falla en el import si dos módulos intentan registrar la misma clave, en
    vez de dejar que uno pise al otro en silencio.
    """
    def _register(func: Step) -> Step:
        if key in _REGISTRY:
            raise ValueError(f"Ya hay un paso registrado con la clave '{key}'")
        _REGISTRY[key] = func
        return func
    return _register


def get(key: str) -> Step:
    """Función registrada para `key`. Lanza KeyError con mensaje accionable
    si `params_p` de algún paso apunta a un módulo que no existe en el
    código — mejor que fallar el run entero con un stack trace pelado.
    """
    try:
        return _REGISTRY[key]
    except KeyError:
        raise KeyError(
            f"No hay implementación de código para el módulo '{key}'. "
            f"Revisá params_p['modulo'] en el catálogo, o si falta importarlo acá."
        ) from None


def available() -> list[str]:
    """Claves registradas, para listar en un log o un chequeo de arranque."""
    return sorted(_REGISTRY)


# Importar cada módulo de pasos acá es lo que lo registra: el decorador
# @step corre por efecto secundario del import. Si se agrega un paso nuevo en
# un archivo aparte, hay que sumar su import a esta lista o el registro no lo
# ve nunca, aunque el archivo exista.
from . import identity  # noqa: E402,F401
from . import clean_noise  # noqa: E402,F401
from . import delete_stopwords  # noqa: E402,F401
from . import normalize_orthography  # noqa: E402,F401
from . import dictionary_filter  # noqa: E402,F401
from . import lemmatize  # noqa: E402,F401
from . import expand_slang  # noqa: E402,F401
from . import llm_process  # noqa: E402,F401
from . import gemma_local  # noqa: E402,F401
from . import gemini_api  # noqa: E402,F401
