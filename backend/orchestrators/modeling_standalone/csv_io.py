"""
Lectura del CSV de entrada: los textos ya preprocesados, con su `id_m`.

El caso normal es la salida de `processing_standalone` (columna
`mensaje_procesado`), pero la columna de texto es un argumento. Se lee entero en
memoria: el modelo necesita el corpus completo, no se puede entrenar por lotes.
"""

import csv
from dataclasses import dataclass
from pathlib import Path

from lib.joblog import JobLog

COLUMNA_TEXTO_DEFAULT = "mensaje_procesado"

# Un mensaje puede superar el límite por defecto del módulo csv (128 KB).
csv.field_size_limit(2**31 - 1)

_CLAVE_CAMPOS_EXTRA = "_campos_sin_declarar"


class ErrorDeEsquemaCSV(Exception):
    """El CSV no se puede usar como entrada. Exit code 2."""


@dataclass(frozen=True)
class Corpus:
    ids: list[int]
    textos: list[str]
    filas_leidas: int
    omitidos_vacios: int
    filas_malformadas: int


def leer_corpus(ruta: Path, columna_texto: str, log: JobLog) -> Corpus:
    """Lee `id_m` y la columna de texto.

    Se omiten, dejando constancia en el log, las filas con texto vacío (lo mismo que
    hace `mensajes_limpios_para_run` con la base: un texto que no sobrevivió al
    preprocesamiento no aporta nada) y las malformadas (más campos que el
    encabezado, o un `id_m` que no es un entero).

    Raises:
        ErrorDeEsquemaCSV: Si faltan columnas, se repite un `id_m` o no queda
            ningún texto.
    """
    ids: list[int] = []
    textos: list[str] = []
    vistos: set[int] = set()
    leidas = vacios = malformadas = 0

    with ruta.open(encoding="utf-8", newline="") as f:
        lector = csv.DictReader(f, restkey=_CLAVE_CAMPOS_EXTRA)
        faltan = [c for c in ("id_m", columna_texto) if c not in (lector.fieldnames or [])]
        if faltan:
            raise ErrorDeEsquemaCSV(
                f"Al CSV '{ruta}' le faltan columnas: {faltan}. Encontradas: {lector.fieldnames}. "
                f"La columna de texto se elige con --columna-texto (por defecto {COLUMNA_TEXTO_DEFAULT})."
            )

        for fila in lector:
            leidas += 1
            id_crudo = fila.get("id_m")
            if _CLAVE_CAMPOS_EXTRA in fila:
                malformadas += 1
                log.warning("fila_malformada", id_m=id_crudo, detalle="más campos que el encabezado")
                continue
            try:
                id_m = int(id_crudo)
            except (TypeError, ValueError):
                malformadas += 1
                log.warning("fila_malformada", id_m=id_crudo, detalle="id_m no es un entero")
                continue

            texto = (fila.get(columna_texto) or "").strip()
            if not texto:
                vacios += 1
                continue
            if id_m in vistos:
                raise ErrorDeEsquemaCSV(f"El id_m {id_m} aparece más de una vez en '{ruta}'.")
            vistos.add(id_m)
            ids.append(id_m)
            textos.append(texto)

    if not ids:
        raise ErrorDeEsquemaCSV(
            f"'{ruta}' no tiene ningún texto en la columna '{columna_texto}' "
            f"({leidas} filas, {vacios} vacías, {malformadas} malformadas)."
        )
    return Corpus(ids, textos, leidas, vacios, malformadas)
