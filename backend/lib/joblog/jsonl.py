"""
Log de corridas en JSON Lines: un archivo por corrida, en
`LOGS_DIR/<area>/<nombre>.jsonl`.

Escritura y lectura viven juntas para que el formato se defina en un solo lugar.
"""

import json
import os
import re
import time
from datetime import datetime
from pathlib import Path

# El directorio se crea en runtime y no en el Dockerfile: el volumen se monta
# encima de esa capa y se llevaría puesto cualquier `mkdir` del build.
LOGS_DIR = Path(os.getenv("LOGS_DIR", "/app/logs"))

# Los nombres llegan desde la URL de la API. Se validan contra un patrón cerrado
# en vez de limpiarlos: sin separadores ni puntos no se sale del directorio.
_NOMBRE_VALIDO = re.compile(r"^[A-Za-z0-9_-]+$")


class JobLog:
    """Escribe el log de UNA corrida. No se reutiliza entre corridas."""

    def __init__(self, area: str, nombre: str, **contexto):
        if not _NOMBRE_VALIDO.match(area) or not _NOMBRE_VALIDO.match(nombre):
            raise ValueError(f"Nombre de log inválido: {area}/{nombre}")
        self.ruta = LOGS_DIR / area / f"{nombre}.jsonl"
        self.ruta.parent.mkdir(parents=True, exist_ok=True)
        # Campos que se repiten en todas las líneas de esta corrida.
        self.contexto = contexto
        self._inicio = time.monotonic()

    @property
    def segundos(self) -> float:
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
        # Abre y cierra en cada línea a propósito: el caso que más interesa
        # diagnosticar es el del proceso que muere sin avisar, y ahí un buffer
        # sin vaciar se pierde entero.
        with self.ruta.open("a", encoding="utf-8") as f:
            f.write(texto + "\n")
        print(texto, flush=True)  # que `docker logs` siga sirviendo

    def info(self, event: str, **campos) -> None:
        self._escribir("INFO", event, **campos)

    def warning(self, event: str, **campos) -> None:
        self._escribir("WARNING", event, **campos)

    def error(self, event: str, **campos) -> None:
        self._escribir("ERROR", event, **campos)


# El reporte de salud no es un log de corrida: es un JSON por parada. Vive en el
# mismo volumen porque la asimetría es la misma —el orquestador escribe, la API
# lee— y así la convención del volumen queda en un solo módulo.
_AREA_SALUD = "salud"


def escribir_diagnostico(datos: dict) -> str:
    """Deja el reporte en el volumen y devuelve su nombre. Uno por parada:
    quedan como historial, y el valor está en compararlos.
    """
    carpeta = LOGS_DIR / _AREA_SALUD
    carpeta.mkdir(parents=True, exist_ok=True)
    nombre = f"{datetime.now():%Y%m%d_%H%M%S}"
    (carpeta / f"{nombre}.json").write_text(
        json.dumps(datos, ensure_ascii=False, indent=2, default=str), encoding="utf-8"
    )
    return nombre


def ultimo_diagnostico() -> dict | None:
    """El reporte más reciente, o None si todavía no hubo ninguna parada."""
    carpeta = LOGS_DIR / _AREA_SALUD
    if not carpeta.is_dir():
        return None
    archivos = sorted(carpeta.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
    if not archivos:
        return None
    try:
        return json.loads(archivos[0].read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return None


def nombre_corrida_schedule(id_schedule: int, momento: datetime | None = None) -> str:
    """`schedule_1_20260824_030000` — un job de recolección no tiene id de corrida."""
    momento = momento or datetime.now()
    return f"schedule_{id_schedule}_{momento:%Y%m%d_%H%M%S}"


def nombre_corrida_run(id_r: int) -> str:
    return f"run_{id_r}"


def prefijo_schedule(id_schedule: int) -> str:
    """`schedule_1_` — el guión bajo final evita que el 1 se lleve las del 10."""
    return f"schedule_{id_schedule}_"


# El mismo formato que arma `nombre_corrida_schedule`, leído al revés.
_CORRIDA_SCHEDULE = re.compile(r"^schedule_(\d+)_\d{8}_\d{6}$")


def id_de_schedule(nombre: str) -> int | None:
    """De qué schedule es esta corrida, o None si el nombre no tiene esa forma.

    Anclada y con la fecha adentro a propósito. Un `split("_")` daría por buena
    cualquier cosa que empiece con `schedule_` y la atribuiría a un id que nadie
    creó nunca, que es peor que no reconocerla.
    """
    coincide = _CORRIDA_SCHEDULE.match(nombre)
    return int(coincide.group(1)) if coincide else None


# ── Lectura (la usa la API) ──────────────────────────────────────────────────

def listar_logs(area: str, prefijo: str | None = None) -> list[str]:
    """Corridas de un área, de la más reciente a la más vieja."""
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


def leer_log(area: str, nombre: str) -> list[dict]:
    """Las líneas de una corrida, ya parseadas."""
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
                # Si el proceso murió a mitad de un write, la última línea queda
                # cortada; se descarta en vez de romper la lectura entera.
                continue
    return lineas
