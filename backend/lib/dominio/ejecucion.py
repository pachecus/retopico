"""Reglas de ejecución de una instancia que valen para todos los que la corren."""


def deriva_hilos(unidad, derivar_hilos) -> bool:
    """Si además de `message_dt` se calcula `thread_dt`: verdadero salvo que
    `derivar_hilos` diga false, y siempre verdadero con `unidad = "hilo"`.

    La usan `nlp_processor.separar_config` (el orquestador local y el ejecutor
    del cluster) y el importador de resultados de la API, que no puede importar
    `nlp_processor`. `derivar_hilos` es el valor de `params_mi`, o True si la
    clave no está.
    """
    return unidad == "hilo" or derivar_hilos is not False
