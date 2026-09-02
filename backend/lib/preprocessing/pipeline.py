"""Encadena pasos de preprocesamiento sobre un texto.

Un pipeline acá es una lista ya resuelta de (clave_modulo, params) en el
orden a aplicar — el mismo orden que `order_ps` en `pipeline_sequence`. Esta
función no sabe nada de la base ni de sesiones de SQLAlchemy a propósito: así
se puede testear con una lista armada a mano, sin levantar una conexión.
`desde_pasos_db` es el puente para cuando el llamador sí tiene filas de la
base (el resultado de `crud.obtener_pipeline_con_pasos`).
"""

from .steps import obtener


def aplicar(texto: str, pasos: list[tuple[str, dict]]) -> str:
    """Aplica cada paso al resultado del anterior, en orden.

    Con `pasos` vacío devuelve `texto` sin tocar — un pipeline sin pasos es
    válido (equivale a la identidad) y no debería ser un caso especial.
    """
    for clave, params in pasos:
        funcion = obtener(clave)
        texto = funcion(texto, params or {})
    return texto


def desde_pasos_db(pasos_db) -> list[tuple[str, dict]]:
    """Convierte las filas de `crud.obtener_pipeline_con_pasos` (ya ordenadas
    por `order_ps`) en la lista de (clave_modulo, params) que espera `aplicar`.

    Lee la clave de código desde `params_p['modulo']` y no desde `name_p`
    (ver `steps/__init__.py` para el porqué). Si un paso no tiene "modulo"
    en `params_p`, es un error de catálogo: se hace evidente acá, antes de
    llegar al dispatch, en vez de que `obtener()` tire un KeyError menos claro.
    """
    resueltos = []
    for fila in pasos_db:
        params = fila.params_p or {}
        if "modulo" not in params:
            raise ValueError(
                f"El paso '{fila.name_p}' (id_p={fila.id_p}) no tiene 'modulo' "
                f"en params_p; no se puede resolver a una implementación de código."
            )
        resueltos.append((params["modulo"], params))
    return resueltos
