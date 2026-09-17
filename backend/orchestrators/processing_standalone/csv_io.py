"""
Contrato del CSV (ver README, sección "Contrato del CSV") y el loop de
lectura/escritura incremental, lote a lote.
"""

import csv
from pathlib import Path

from lib.joblog import JobLog
from lib.preprocessing import apply

# Columnas que tiene que traer el CSV de entrada. Solo id_m y mensaje se usan
# para procesar; el resto viaja intacto al output (ver README, sección
# "Contrato del CSV") para no perder trazabilidad fuera de la base.
COLUMNAS_ENTRADA_REQUERIDAS = ["id_m", "red_social", "foro", "thread", "fecha", "mensaje"]

# `restkey` explícito: si una fila trae más campos que el encabezado (el caso
# típico es una coma sin comillar dentro de "mensaje"), csv.DictReader los
# junta bajo esta clave en vez de perderlos en silencio o hacer explotar el
# DictWriter de salida más abajo con una clave inesperada.
_CLAVE_CAMPOS_EXTRA = "_campos_sin_declarar"


class ErrorDeEsquemaCSV(Exception):
    """El CSV de entrada no tiene las columnas esperadas. Exit code 2."""


def _validar_columnas_csv(fieldnames: list[str] | None, ruta_csv: Path) -> None:
    if fieldnames is None:
        raise ErrorDeEsquemaCSV(f"El CSV de entrada '{ruta_csv}' está vacío (sin encabezado).")

    faltantes = [c for c in COLUMNAS_ENTRADA_REQUERIDAS if c not in fieldnames]
    if faltantes:
        raise ErrorDeEsquemaCSV(
            f"Al CSV de entrada '{ruta_csv}' le faltan columnas requeridas: {faltantes}. "
            f"Esperadas: {COLUMNAS_ENTRADA_REQUERIDAS}. Encontradas: {fieldnames}."
        )


def procesar_csv(
    ruta_entrada: Path,
    ruta_salida: Path,
    pasos: list[tuple[str, dict]],
    tamano_lote: int,
    log: JobLog,
) -> tuple[int, int]:
    """Lee `ruta_entrada`, aplica `pasos` a cada mensaje y escribe
    `ruta_salida` con la columna extra `mensaje_procesado`.

    Lectura y escritura incremental, lote a lote: no se acumula el CSV
    entero en memoria (ver README, "Por qué lotes y no todo en memoria" —
    pensado para volúmenes tipo los 12,5M de mensajes de
    lib/nlp_processor/README.md).

    Devuelve `(procesados, fallidos)`.
    """
    ruta_salida.parent.mkdir(parents=True, exist_ok=True)

    procesados = 0
    fallidos = 0

    with ruta_entrada.open(encoding="utf-8", newline="") as f_in:
        lector = csv.DictReader(f_in, restkey=_CLAVE_CAMPOS_EXTRA)
        _validar_columnas_csv(lector.fieldnames, ruta_entrada)

        columnas_salida = list(lector.fieldnames) + ["mensaje_procesado"]

        with ruta_salida.open("w", encoding="utf-8", newline="") as f_out:
            escritor = csv.DictWriter(f_out, fieldnames=columnas_salida)
            escritor.writeheader()

            lote: list[dict] = []

            def _flush(lote: list[dict]) -> None:
                nonlocal procesados, fallidos
                if not lote:
                    return
                for fila in lote:
                    campos_extra = fila.pop(_CLAVE_CAMPOS_EXTRA, None)
                    if campos_extra is not None:
                        # Fila con más campos de los que declara el encabezado:
                        # probablemente una coma sin comillar dentro de
                        # "mensaje" en el CSV de origen. No se adivina dónde
                        # va cada pedazo — se deja constancia y se sigue con
                        # el resto del lote, en vez de tirar abajo la corrida
                        # entera o escribir una fila con datos mal alineados.
                        fallidos += 1
                        fila["mensaje_procesado"] = ""
                        log.warning(
                            "fila_malformada",
                            id_m=fila.get("id_m"),
                            detalle=(
                                "la fila tiene más columnas de las declaradas en el "
                                "encabezado; probable coma sin comillar dentro de "
                                "'mensaje' en el CSV de origen."
                            ),
                            campos_extra=campos_extra,
                        )
                        continue
                    try:
                        fila["mensaje_procesado"] = apply(fila.get("mensaje") or "", pasos)
                    except Exception as e:
                        # Un mensaje roto no tira abajo todo el backfill: se
                        # deja constancia en el log y en el CSV de salida
                        # (columna vacía), y se sigue con el resto del lote.
                        fallidos += 1
                        fila["mensaje_procesado"] = ""
                        log.warning(
                            "mensaje_fallido",
                            id_m=fila.get("id_m"),
                            error=f"{type(e).__name__}: {e}",
                        )
                escritor.writerows(lote)
                f_out.flush()
                procesados += len(lote)
                log.info("progreso", procesados=procesados, fallidos=fallidos, secs=log.segundos)

            for fila in lector:
                lote.append(fila)
                if len(lote) >= tamano_lote:
                    _flush(lote)
                    lote = []
            _flush(lote)  # último lote, puede ser más chico que tamano_lote

    return procesados, fallidos
