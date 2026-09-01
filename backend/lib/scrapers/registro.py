"""Qué scraper corresponde a cada `service_s` de la tabla `schedule`."""

from . import youtube


class ScraperNoRegistrado(Exception):
    """No hay scraper para ese `service_s`."""


# La clave es el `service_s` del schedule, que en el frontend se escribe a mano.
SCRAPERS: dict = {
    youtube.SERVICE_S: youtube.ejecutar,
}


def obtener(service_s: str):
    """El scraper de un servicio. **Lanza** si no hay ninguno.

    Lanzar y no pasar de largo es a propósito: así el job cierra en ERROR y se
    ve, en vez de dar por terminado algo que nunca corrió. Como `service_s` se
    escribe a mano, un typo es el caso más probable de todos.
    """
    try:
        return SCRAPERS[service_s]
    except KeyError:
        registrados = ", ".join(sorted(SCRAPERS)) or "ninguno"
        raise ScraperNoRegistrado(
            f"No hay scraper para service_s={service_s!r}. Registrados: {registrados}"
        ) from None
