"""Carga de archivos de stopwords compartida entre modelos de tópicos."""

from __future__ import annotations

from pathlib import Path

# Las mismas listas de palabras que usa el paso `delete_stopwords` del
# preprocesamiento. Ese directorio no se versiona (ver .gitignore): cada entorno
# tiene que tener sus archivos.
DIRECTORIO_STOPWORDS = (
    Path(__file__).resolve().parents[2] / "preprocessing" / "hardware"
)


def leer_stopwords(archivo: str) -> list[str]:
    """Lee una lista de stopwords (una palabra por línea) de `DIRECTORIO_STOPWORDS`.

    Solo se acepta el nombre del archivo, no una ruta, por el mismo motivo que en
    `delete_stopwords`: un parámetro de la base no debería poder leer cualquier
    archivo del sistema.

    Raises:
        FileNotFoundError: Si el archivo no está.
    """
    ruta = DIRECTORIO_STOPWORDS / Path(archivo).name
    if not ruta.is_file():
        disponibles = sorted(p.name for p in DIRECTORIO_STOPWORDS.glob("*.txt"))
        raise FileNotFoundError(
            f"No se encontró la lista de stopwords '{Path(archivo).name}' en "
            f"{DIRECTORIO_STOPWORDS}. Disponibles: {disponibles}."
        )
    with ruta.open(encoding="utf-8") as f:
        return sorted({linea.strip().lower() for linea in f if linea.strip()})
