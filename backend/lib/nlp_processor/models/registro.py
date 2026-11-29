"""Qué clase de modelo corresponde a cada algoritmo de tópicos.

Análogo a `lib/collectors/registro.py`: la clave es `name_mdl` de la tabla
`model`, normalizado a minúsculas. Agregar un modelo nuevo es registrarlo acá
y crear su clase en un módulo aparte; no hay que tocar el orquestador.
"""

from .base import BaseTopicModel
from .bdp import BDPModel
from .bertopic_model import BERTopicModel
from .btm import BTMModel
from .lda import LDAModel
from .gsdmm import GSDMMModel
from .etm import ETMModel
from .llm import LLMTopicModel
from .llm_dos_modelos import LLMDosModelosTopicModel


class ModeloNoRegistrado(Exception):
    """No hay implementación para ese nombre de modelo."""


# La clave es `name_mdl` en minúsculas. Lanzar y no pasar de largo es a
# propósito: así el run cierra en ERROR y se ve, en vez de dar por terminado
# algo que nunca corrió.
MODELOS: dict[str, type[BaseTopicModel]] = {
    "btm": BTMModel,
    "bdp": BDPModel,
    "llm": LLMTopicModel,
    "llm_dos_modelos": LLMDosModelosTopicModel,
    "bertopic": BERTopicModel,
    "lda": LDAModel,
    "gsdmm": GSDMMModel,
    "etm": ETMModel,
}


def obtener_clase(name_mdl: str) -> type[BaseTopicModel]:
    """La clase de modelo para un `name_mdl`. **Lanza** si no hay ninguna."""
    try:
        return MODELOS[name_mdl.strip().lower()]
    except KeyError:
        registrados = ", ".join(sorted(MODELOS)) or "ninguno"
        raise ModeloNoRegistrado(
            f"No hay implementación para el modelo {name_mdl!r}. "
            f"Registrados: {registrados}"
        ) from None
