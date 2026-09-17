"""
Ejecutor standalone de preprocesamiento: corre `lib.preprocessing.apply()`
sobre un CSV, con un archivo de configuración en vez del catálogo de base de
datos. Pensado para el cluster contratado para cargas pesadas, donde no hay
Postgres, `lib.db_manager`, API ni frontend levantados.

Es el análogo standalone de `orchestrators/processing/main.py`, pero:

- No consume la tabla `run` como cola: recibe un CSV de entrada y un archivo
  de configuración por argumentos, corre una sola vez y termina (job, no
  daemon).
- No toca `lib.db_manager` en ningún punto del árbol de imports (ver README:
  "Por qué no hay ningún import de lib.db_manager").
- Usa `lib.preprocessing.from_file_steps` en vez de `from_db_steps` para
  armar los pasos; `apply()` es exactamente la misma función, sin tocar.
- Loguea con `lib.joblog.JobLog` tal cual, sin adaptarlo: ya está desacoplado
  de la base, así que los logs de esta corrida quedan en el mismo formato
  JSONL que el resto del proyecto.

Este archivo es sólo el entrypoint (argparse, wiring, exit codes). La lógica
está separada en tres módulos, cada uno testeable por separado:

- `config.py`: parsea el archivo de configuración YAML y resuelve
  `pipeline.steps`.
- `csv_io.py`: el contrato de columnas del CSV y el loop de lectura/escritura
  por lotes.
- `nombres.py`: el nombre de corrida para JobLog.

No son un paquete (`processing_standalone/` no tiene `__init__.py`): `run.sh`
invoca este archivo directo como script (`python3 main.py ...`), así que los
tres módulos se importan por nombre a secas — Python agrega el directorio del
script a `sys.path` automáticamente. `run.sh` no cambia.

Ver README.md de esta carpeta para el contrato completo del CSV, el formato
del archivo de configuración y los códigos de salida.
"""

import sys
from argparse import ArgumentParser, Namespace
from pathlib import Path
from datetime import datetime

from config import ErrorDeConfiguracion, advertir_si_autocorrect, cargar_config, metadata_run
from csv_io import ErrorDeEsquemaCSV, procesar_csv
from nombres import nombre_corrida_standalone
from lib.joblog import JobLog
from lib.preprocessing import available

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

# Mismo criterio que TAMAÑO_LOTE en orchestrators/processing/main.py: ni muy
# chico (overhead de I/O por lote) ni muy grande (memoria) para volúmenes del
# orden de los 12,5M de mensajes que menciona lib/nlp_processor/README.md.
TAMAÑO_LOTE_DEFAULT = 1000


def _momento() -> str:
    return f"{datetime.now():%Y-%m-%d %H:%M:%S}"


def _log_stdout(mensaje: str) -> None:
    # Mismo estilo que main.py del orquestador real: "[YYYY-MM-DD HH:MM:SS] ...".
    print(f"[{_momento()}] {mensaje}", flush=True)


def procesar(
    ruta_entrada: Path,
    ruta_config: Path,
    ruta_salida: Path,
    tamano_lote: int,
) -> None:
    pasos, config_data = cargar_config(ruta_config)

    nombre_pipeline = (config_data.get("pipeline") or {}).get("name")
    nombre_corrida = nombre_corrida_standalone(nombre_pipeline)

    # `run` es sólo metadata de trazabilidad (id_r/desc_r si el YAML viene de
    # `GET /runs/{id_r}/exportar/yaml`); este ejecutor no la interpreta — ver
    # docstring de `config.metadata_run`.
    log = JobLog(
        "processing_standalone",
        nombre_corrida,
        pipeline=nombre_pipeline,
        entrada=str(ruta_entrada),
        salida=str(ruta_salida),
        tamano_lote=tamano_lote,
        run=metadata_run(config_data) or None,
    )

    log.info(
        "start",
        pasos=[modulo for modulo, _ in pasos],
        modulos_disponibles=available(),
    )
    advertir_si_autocorrect(pasos, log)

    procesados, fallidos = procesar_csv(ruta_entrada, ruta_salida, pasos, tamano_lote, log)

    log.info("preprocesamiento_completo", procesados=procesados, fallidos=fallidos, secs=log.segundos)


def _parse_args(argv: list[str]) -> Namespace:
    parser = ArgumentParser(
        description=(
            "Ejecutor standalone de preprocesamiento: aplica un pipeline "
            "configurado por archivo sobre un CSV, sin depender de la base de datos."
        )
    )
    parser.add_argument("--input", required=True, type=Path, help="CSV de entrada.")
    parser.add_argument("--config", required=True, type=Path, help="Archivo de configuración YAML.")
    parser.add_argument("--output", required=True, type=Path, help="CSV de salida.")
    parser.add_argument(
        "--batch-size",
        type=int,
        default=TAMAÑO_LOTE_DEFAULT,
        help=f"Mensajes por lote (default: {TAMAÑO_LOTE_DEFAULT}).",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv if argv is not None else sys.argv[1:])

    if not args.input.is_file():
        _log_stdout(f"error: no se encontró el CSV de entrada: {args.input}")
        return 2

    if args.batch_size <= 0:
        _log_stdout(f"error: --batch-size tiene que ser mayor a 0 (recibido: {args.batch_size})")
        return 1

    try:
        procesar(args.input, args.config, args.output, args.batch_size)
    except ErrorDeConfiguracion as e:
        _log_stdout(f"error de configuración: {e}")
        return 1
    except ErrorDeEsquemaCSV as e:
        _log_stdout(f"error de esquema en el CSV: {e}")
        return 2
    except Exception as e:
        _log_stdout(f"error inesperado: {type(e).__name__}: {e}")
        return 3

    return 0


if __name__ == "__main__":
    sys.exit(main())
