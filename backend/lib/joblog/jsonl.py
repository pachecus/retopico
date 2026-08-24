"""
Implementación del log de corridas en JSON Lines.

Un archivo por corrida, en `LOGS_DIR/<area>/<nombre>.jsonl`:

    logs/scraping/schedule_1_20260824_030000.jsonl
    logs/processing/run_42.jsonl

Una corrida de scraping no tiene id propio, así que se identifica por job más
fecha y hora; un run sí lo tiene.

Escritura y lectura viven en el mismo módulo a propósito: el formato se define en
un solo lugar y no puede desincronizarse entre quien escribe y quien lee.
"""

import json
import os
import re
import time
from datetime import datetime
from pathlib import Path

# El volumen compartido con la API. El directorio se crea en runtime y no en el
# Dockerfile: el volumen se monta encima de esa capa y se llevaría puesto
# cualquier `mkdir` que se hiciera al construir la imagen.
LOGS_DIR = Path(os.getenv("LOGS_DIR", "/app/logs"))

# Los nombres de archivo llegan desde la URL de la API, así que se validan contra
# un patrón cerrado en vez de intentar limpiarlos. Sin separadores ni puntos no
# hay forma de salir del directorio.
_NOMBRE_VALIDO = re.compile(r"^[A-Za-z0-9_-]+$")


class JobLog:
    """Escribe el log de UNA corrida. No se reutiliza entre corridas."""

    def __init__(self, area: str, nombre: str, **contexto):
        if not _NOMBRE_VALIDO.match(area) or not _NOMBRE_VALIDO.match(nombre):
            raise ValueError(f"Nombre de log inválido: {area}/{nombre}")
        self.ruta = LOGS_DIR / area / f"{nombre}.jsonl"
        self.ruta.parent.mkdir(parents=True, exist_ok=True)
        # Campos que se repiten en todas las líneas de esta corrida (el job, el
        # servicio) para no tener que pasarlos de nuevo en cada llamada.
        self.contexto = contexto
        self._inicio = time.monotonic()

    @property
    def segundos(self) -> float:
        """Cuánto lleva la corrida. Para el campo `secs` del evento de cierre."""
        return round(time.monotonic() - self._inicio, 2)

    def _escribir(self, level: str, event: str, **campos) -> None:
        linea = {
            "ts": datetime.now().isoformat(timespec="milliseconds"),
            "level": level,
            "event": event,
            **self.contexto,
            **campos,
        }
        texto = json.dumps(linea, ensure_ascii=False, default=str)
        # Se abre y se cierra en cada línea a propósito. Es más lento que
        # mantener el archivo abierto, pero acá importa más que el log sobreviva:
        # el caso que más interesa diagnosticar es justamente el del proceso que
        # muere sin avisar, y ahí un buffer sin vaciar se pierde entero.
        with self.ruta.open("a", encoding="utf-8") as f:
            f.write(texto + "\n")
        # Además a stdout, para que `docker logs` siga sirviendo.
        print(texto, flush=True)

    def info(self, event: str, **campos) -> None:
        self._escribir("INFO", event, **campos)

    def warning(self, event: str, **campos) -> None:
        self._escribir("WARNING", event, **campos)

    def error(self, event: str, **campos) -> None:
        self._escribir("ERROR", event, **campos)


def nombre_corrida_schedule(id_schedule: int, momento: datetime | None = None) -> str:
    """`schedule_1_20260824_030000` — job más fecha y hora."""
    momento = momento or datetime.now()
    return f"schedule_{id_schedule}_{momento:%Y%m%d_%H%M%S}"


def nombre_corrida_run(id_r: int) -> str:
    """`run_42` — un run ya tiene id propio."""
    return f"run_{id_r}"


# ── Lectura (la usa la API) ──────────────────────────────────────────────────

def listar_logs(area: str, prefijo: str | None = None) -> list[str]:
    """Nombres de las corridas registradas en un área, de la más reciente a la
    más vieja. Devuelve lista vacía si todavía no corrió nada.

    Con `prefijo` devuelve sólo las de un job puntual: `schedule_1_` trae las
    corridas del schedule 1 y no las del 10. El filtro vive acá y no en la API
    porque el que sabe cómo se arman los nombres es este módulo.
    """
    if not _NOMBRE_VALIDO.match(area):
        raise ValueError(f"Área inválida: {area}")
    if prefijo is not None and not _NOMBRE_VALIDO.match(prefijo):
        raise ValueError(f"Prefijo inválido: {prefijo}")
    carpeta = LOGS_DIR / area
    if not carpeta.is_dir():
        return []
    patron = f"{prefijo}*.jsonl" if prefijo else "*.jsonl"
    archivos = sorted(carpeta.glob(patron), key=lambda p: p.stat().st_mtime, reverse=True)
    return [p.stem for p in archivos]


def prefijo_schedule(id_schedule: int) -> str:
    """`schedule_1_` — para filtrar las corridas de un job puntual.

    El guión bajo final importa: sin él, el schedule 1 se llevaría también las
    corridas del 10, del 11 y del 100.
    """
    return f"schedule_{id_schedule}_"


def leer_log(area: str, nombre: str) -> list[dict]:
    """Las líneas de una corrida, ya parseadas.

    Las líneas que no parsean se descartan en silencio en vez de romper la
    lectura entera: si el proceso murió a mitad de un `write`, la última línea
    puede quedar cortada, y justamente en ese caso es cuando más se quiere poder
    leer las anteriores.
    """
    if not _NOMBRE_VALIDO.match(area) or not _NOMBRE_VALIDO.match(nombre):
        raise ValueError(f"Nombre de log inválido: {area}/{nombre}")
    ruta = LOGS_DIR / area / f"{nombre}.jsonl"
    if not ruta.is_file():
        raise FileNotFoundError(f"No hay log para {area}/{nombre}")

    lineas = []
    with ruta.open(encoding="utf-8") as f:
        for cruda in f:
            cruda = cruda.strip()
            if not cruda:
                continue
            try:
                lineas.append(json.loads(cruda))
            except json.JSONDecodeError:
                continue
    return lineas
