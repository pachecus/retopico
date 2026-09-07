"""Encadena pasos de preprocesamiento sobre un texto.

Un pipeline acá es una lista ya resuelta de (clave_modulo, params) en el
orden a aplicar: el mismo orden que `order_ps` en `pipeline_sequence`. Esta
función no sabe nada de la base ni de sesiones de SQLAlchemy a propósito: así
se puede testear con una lista armada a mano, sin levantar una conexión.
`from_db_steps` es el puente para cuando el llamador sí tiene filas de la
base (el resultado de `crud.obtener_pipeline_con_pasos`).
"""

from .steps import get


def apply(text: str, steps: list[tuple[str, dict]]) -> str:
    """Aplica cada paso al resultado del anterior, en orden.

    Con `steps` vacío devuelve `text` sin tocar: un pipeline sin pasos es
    válido (equivale a la identidad) y no debería ser un caso especial.
    """
    for key, params in steps:
        function = get(key)
        text = function(text, params or {})
    return text


def from_db_steps(db_steps) -> list[tuple[str, dict]]:
    """Convierte las filas de `crud.obtener_pipeline_con_pasos` (ya ordenadas
    por `order_ps`) en la lista de (clave_modulo, params) que espera `apply`.

    Lee la clave de código desde `params_p['modulo']` y no desde `name_p`
    (ver `steps/__init__.py` para el porqué). Si un paso no tiene "modulo"
    en `params_p`, es un error de catálogo: se hace evidente acá, antes de
    llegar al dispatch, en vez de que `get()` tire un KeyError menos claro.
    """
    resolved = []
    for row in db_steps:
        params = row.params_p or {}
        if "modulo" not in params:
            raise ValueError(
                f"El paso '{row.name_p}' (id_p={row.id_p}) no tiene 'modulo' "
                f"en params_p; no se puede resolver a una implementación de código."
            )
        resolved.append((params["modulo"], params))
    return resolved
