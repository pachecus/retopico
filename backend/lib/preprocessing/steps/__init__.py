"""Registro de pasos de preprocesamiento.

Cada paso es una función con la firma `(texto: str, params: dict) -> str`:
misma entrada, misma salida. Esa simetría es lo que permite encadenarlos sin
que un paso necesite saber qué vino antes o qué viene después — el pipeline
completo también termina teniendo esa firma, por eso ver el resultado de una
identidad ya deja claro el patrón antes de escribir nada que limpie texto de
verdad.

La clave con la que un paso se registra acá NO es `name_p` (el nombre que se
ve en el catálogo desde el frontend, y que un usuario puede editar). Es un
identificador de código, fijo, que `params_p` referencia con la clave
"modulo". Así:

- Un módulo del catálogo se puede renombrar sin romper el dispatch.
- Dos filas de `preprocessing` con distinta `version_p` pueden apuntar al
  mismo módulo de código si lo que cambió fue la configuración (otra lista de
  stopwords, otro `params_p`) y no la lógica.
- Si `params_p` no trae "modulo", es un error de configuración del catálogo,
  no algo que el código deba adivinar.
"""

from collections.abc import Callable

Paso = Callable[[str, dict], str]

_REGISTRO: dict[str, Paso] = {}


def paso(clave: str):
    """Decorador: registra una función como el paso `clave`.

    Falla en el import si dos módulos intentan registrar la misma clave, en
    vez de dejar que uno pise al otro en silencio.
    """
    def _registrar(func: Paso) -> Paso:
        if clave in _REGISTRO:
            raise ValueError(f"Ya hay un paso registrado con la clave '{clave}'")
        _REGISTRO[clave] = func
        return func
    return _registrar


def obtener(clave: str) -> Paso:
    """La función registrada para `clave`. Lanza KeyError con mensaje
    accionable si `params_p` de algún paso apunta a un módulo que no existe
    en el código — mejor que fallar el run entero con un stack trace pelado.
    """
    try:
        return _REGISTRO[clave]
    except KeyError:
        raise KeyError(
            f"No hay implementación de código para el módulo '{clave}'. "
            f"Revisá params_p['modulo'] en el catálogo, o si falta importarlo acá."
        ) from None


def disponibles() -> list[str]:
    """Claves registradas, para listar en un log o un chequeo de arranque."""
    return sorted(_REGISTRO)


# Importar cada módulo de pasos acá es lo que lo registra: el decorador
# @paso corre por efecto secundario del import. Si se agrega un paso nuevo en
# un archivo aparte, hay que sumar su import a esta lista o el registro no lo
# ve nunca, aunque el archivo exista.
from . import identity  # noqa: E402,F401
from . import clean_noise  # noqa: E402,F401
from . import delete_stopwords  # noqa: E402,F401
from . import normalize_orthography  # noqa: E402,F401
from . import dictionary_filter  # noqa: E402,F401
