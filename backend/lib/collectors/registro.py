"""Qué recolector corresponde a cada red social."""

from . import (
    forobolso, gameover, montevideoportal, reddit, uruguaymilitaria, youtube,
)

class RecolectorNoRegistrado(Exception):
    """No hay recolector para esa red."""


# La clave es el `name_sm` de la red, normalizado. No el `service_s`: ese se
# escribe a mano en el frontend y es sólo una etiqueta.
RECOLECTORES: dict = {
    forobolso.RED: forobolso.ejecutar,
    montevideoportal.RED: montevideoportal.ejecutar,
    reddit.RED: reddit.ejecutar,
    gameover.RED: gameover.ejecutar,
    uruguaymilitaria.RED: uruguaymilitaria.ejecutar,
    youtube.RED: youtube.ejecutar,
}


def obtener(name_sm: str):
    """El recolector de una red. **Lanza** si no hay ninguno.

    Lanzar y no pasar de largo es a propósito: así el job cierra en ERROR y se
    ve, en vez de dar por terminado algo que nunca corrió.
    """
    try:
        return RECOLECTORES[name_sm.strip().lower()]
    except KeyError:
        registrados = ", ".join(sorted(RECOLECTORES)) or "ninguno"
        raise RecolectorNoRegistrado(
            f"No hay recolector para la red {name_sm!r}. Registradas: {registrados}"
        ) from None
