"""Encadena pasos de preprocesamiento sobre un texto.

Un pipeline acá es una lista ya resuelta de (clave_modulo, params) en el
orden a aplicar: el mismo orden que `order_ps` en `pipeline_sequence`. Esta
función no sabe nada de la base ni de sesiones de SQLAlchemy a propósito: así
se puede testear con una lista armada a mano, sin levantar una conexión.
`from_db_steps` es el puente para cuando el llamador sí tiene filas de la
base (el resultado de `crud.obtener_pipeline_con_pasos`).
"""

from .steps import available, get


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


def from_file_steps(config: dict) -> list[tuple[str, dict]]:
    """Convierte un archivo de configuración del cluster (ya parseado a dict,
    típicamente desde YAML) en la lista de (clave_modulo, params) que espera
    `apply`. Es el equivalente de `from_db_steps` para corridas sin base de
    datos — mismo contrato de entrada/salida (`params_p` con "modulo" adentro
    se traduce 1:1 a un `dict` de configuración con "modulo" adentro), pensado
    para el ejecutor de cluster que no tiene catálogo (ver
    `orchestrators/cluster/cluster_preprocessing`).

    A propósito NO lee ni parsea el archivo: recibe el dict ya cargado, igual
    que `from_db_steps` recibe filas ya traídas y no abre la conexión. Separar
    "leer el archivo" (YAML/JSON, responsabilidad del llamador) de "resolver
    steps" mantiene esta función testeable con un dict armado a mano, sin
    depender de un archivo en disco.

    Se espera la forma:

        {"pipeline": {"name": "...", "steps": [{"modulo": "clean_noise", ...}, ...]}}

    A diferencia de `from_db_steps` (que confía en que el catálogo ya fue
    validado en algún punto de la aplicación real), acá no hay ese resguardo:
    esta es la primera vez que estos datos se ven, así que valida además cada
    "modulo" contra `available()` y falla ANTES de devolver nada — un error de
    config tiene que aparecer al arrancar el ejecutor del cluster, no a mitad
    de un backfill de millones de mensajes.
    """
    if not isinstance(config, dict):
        raise ValueError(
            "El archivo de configuración tiene que parsear a un objeto/mapa "
            f"en la raíz; se recibió {type(config).__name__}."
        )

    pipeline_cfg = config.get("pipeline")
    if not isinstance(pipeline_cfg, dict):
        raise ValueError(
            "El archivo de configuración necesita una clave 'pipeline' (objeto) "
            "en la raíz, con 'steps' adentro."
        )

    raw_steps = pipeline_cfg.get("steps")
    if not isinstance(raw_steps, list) or not raw_steps:
        raise ValueError(
            "'pipeline.steps' tiene que ser una lista no vacía de pasos, cada "
            "uno con su 'modulo' (ver README de orchestrators/cluster/cluster_preprocessing)."
        )

    known_modules = set(available())
    resolved = []
    for index, raw in enumerate(raw_steps):
        if not isinstance(raw, dict) or "modulo" not in raw:
            raise ValueError(
                f"El paso #{index} de 'pipeline.steps' no tiene 'modulo'; no se "
                f"puede resolver a una implementación de código. Cada paso tiene "
                f"que tener la forma {{'modulo': '<clave>', ...parámetros}}."
            )

        module_key = raw["modulo"]
        if module_key not in known_modules:
            raise ValueError(
                f"El paso #{index} referencia el módulo '{module_key}', que no "
                f"está registrado en código. Módulos disponibles: "
                f"{sorted(known_modules)}. Revisá 'pipeline.steps[{index}].modulo' "
                f"en el archivo de configuración."
            )

        resolved.append((module_key, raw))

    return resolved
