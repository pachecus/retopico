"""
Ejecutor standalone de preprocesamiento: corre `lib.preprocessing.apply()`
sobre un CSV, con un archivo de configuración en vez del catálogo de base de
datos. Pensado para el cluster contratado para cargas pesadas, donde no hay
MariaDB, `lib.db_manager`, API ni frontend levantados.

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

Este archivo es sólo el entrypoint (argparse, wiring, exit codes, resumen).
La lógica está separada en tres módulos, cada uno testeable por separado:

- `config.py`: parsea el archivo de configuración YAML, resuelve
  `pipeline.steps` y hace la prueba de arranque de los pasos.
- `csv_io.py`: el contrato de columnas del CSV y el loop de lectura/escritura
  por lotes, con checkpoint para reanudar.
- `nombres.py`: el nombre de corrida para JobLog.

No son un paquete (`processing_standalone/` no tiene `__init__.py`): `run.sh`
invoca este archivo directo como script (`python3 main.py ...`), así que los
tres módulos se importan por nombre a secas — Python agrega el directorio del
script a `sys.path` automáticamente.

Ver README.md de esta carpeta para el contrato completo del CSV, el formato
del archivo de configuración y los códigos de salida.
"""

import sys
from argparse import ArgumentParser, Namespace
from datetime import datetime
from pathlib import Path

from config import (
    ErrorAlInicializarPasos,
    ErrorDeConfiguracion,
    advertir_si_autocorrect,
    cargar_config,
    huella_config,
    metadata_run,
    probar_pasos,
)
from csv_io import DemasiadosFallos, ErrorDeEsquemaCSV, ErrorDeReanudacion, procesar_csv
from nombres import nombre_corrida_standalone
from lib.joblog import JobLog
from lib.preprocessing import available

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

# Mismo criterio que TAMAÑO_LOTE en orchestrators/processing/main.py: ni muy
# chico (overhead de I/O por lote) ni muy grande (memoria) para volúmenes del
# orden de los 12,5M de mensajes que menciona lib/nlp_processor/README.md.
TAMAÑO_LOTE_DEFAULT = 1000

# Porcentaje de mensajes fallidos en un lote a partir del cual se corta la
# corrida (ver csv_io.DemasiadosFallos). 100 lo desactiva.
MAX_FALLOS_LOTE_DEFAULT = 50.0


def _momento() -> str:
    return f"{datetime.now():%Y-%m-%d %H:%M:%S}"


def _log_stdout(mensaje: str) -> None:
    # Mismo estilo que main.py del orquestador real: "[YYYY-MM-DD HH:MM:SS] ...".
    print(f"[{_momento()}] {mensaje}", flush=True)


def _memoria_maxima_mb() -> float | None:
    """Pico de memoria del proceso (RSS). `resource` no existe en Windows
    (donde sólo se prueba a mano); en el cluster (Linux) sí, y `ru_maxrss`
    viene en KB."""
    try:
        import resource
    except ImportError:
        return None
    return round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024, 1)


def _duracion(segundos: float) -> str:
    horas, resto = divmod(int(segundos), 3600)
    minutos, segs = divmod(resto, 60)
    return f"{horas}h {minutos:02d}m {segs:02d}s"


def _escribir_resumen(ruta: Path | None, datos: dict) -> None:
    """Resumen de la corrida en texto plano, "clave: valor" por línea. Lo
    lee `run.sh` para el correo de fin; no se usa para nada más, así que un
    error al escribirlo no debe tapar el resultado real de la corrida.
    """
    if ruta is None:
        return
    datos = {clave: valor for clave, valor in datos.items() if valor is not None}
    ancho = max(len(clave) for clave in datos) + 1
    try:
        ruta.write_text(
            "".join(f"{clave + ':':<{ancho}} {valor}\n" for clave, valor in datos.items()),
            encoding="utf-8",
        )
    except OSError as e:
        _log_stdout(f"aviso: no se pudo escribir el resumen en {ruta}: {e}")


def procesar(
    ruta_entrada: Path,
    ruta_config: Path,
    ruta_salida: Path,
    tamano_lote: int,
    reanudar: bool,
    max_fallos_lote: float,
    resumen: dict,
) -> None:
    """Corre la corrida completa. Va completando `resumen` a medida que
    avanza, para que el llamador tenga los datos aunque se corte con una
    excepción a mitad de camino."""
    pasos, config_data = cargar_config(ruta_config)

    nombre_pipeline = (config_data.get("pipeline") or {}).get("name")
    nombre_corrida = nombre_corrida_standalone(nombre_pipeline)
    resumen["Pipeline"] = nombre_pipeline or "(sin nombre)"
    resumen["Pasos"] = " -> ".join(modulo for modulo, _ in pasos)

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
        reanudar=reanudar,
        run=metadata_run(config_data) or None,
    )
    resumen["Log detallado"] = str(log.ruta)

    log.info(
        "start",
        pasos=[modulo for modulo, _ in pasos],
        modulos_disponibles=available(),
    )
    advertir_si_autocorrect(pasos, log)

    resumen["Prueba de arranque"] = f"{probar_pasos(pasos, log)} s (incluye carga de modelos)"

    resultado = procesar_csv(
        ruta_entrada,
        ruta_salida,
        pasos,
        tamano_lote,
        log,
        huella_config=huella_config(pasos),
        reanudar=reanudar,
        max_fallos_lote=max_fallos_lote,
    )

    if resultado.ya_completa:
        resumen["Nota"] = "la salida ya estaba completa; no se procesó nada"
    else:
        resumen["Filas en la salida"] = resultado.filas_en_salida
        resumen["  procesadas ahora"] = resultado.procesadas
        resumen["  retomadas de antes"] = resultado.retomadas
        resumen["Fallidas (esta corrida)"] = resultado.fallidas
        if resultado.segundos_procesando:
            velocidad = resultado.procesadas / resultado.segundos_procesando
            resumen["Velocidad"] = f"{velocidad:.1f} mensajes/s"
    resumen["Salida"] = str(ruta_salida)

    log.info(
        "preprocesamiento_completo",
        procesadas=resultado.procesadas,
        retomadas=resultado.retomadas,
        fallidas=resultado.fallidas,
        ya_completa=resultado.ya_completa,
        secs=log.segundos,
    )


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
    parser.add_argument(
        "--reanudar",
        action="store_true",
        help="Continuar una corrida cortada desde su último checkpoint (ver README).",
    )
    parser.add_argument(
        "--max-fallos-lote",
        type=float,
        default=MAX_FALLOS_LOTE_DEFAULT,
        help=(
            "Porcentaje de mensajes fallidos en un lote a partir del cual se corta "
            f"la corrida (default: {MAX_FALLOS_LOTE_DEFAULT:.0f}; 100 lo desactiva)."
        ),
    )
    parser.add_argument(
        "--resumen",
        type=Path,
        help="Archivo donde dejar un resumen de la corrida en texto plano (run.sh lo usa para el correo).",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv if argv is not None else sys.argv[1:])
    inicio = datetime.now()
    # "Estado" primero para que encabece el resumen; se completa al final.
    resumen: dict = {"Estado": None, "Inicio": f"{inicio:%Y-%m-%d %H:%M:%S}"}

    codigo, error = 0, None
    if not args.input.is_file():
        codigo, error = 2, f"no se encontró el CSV de entrada: {args.input}"
    elif args.batch_size <= 0:
        codigo, error = 1, f"--batch-size tiene que ser mayor a 0 (recibido: {args.batch_size})"
    elif not 0 <= args.max_fallos_lote <= 100:
        codigo, error = 1, f"--max-fallos-lote tiene que estar entre 0 y 100 (recibido: {args.max_fallos_lote})"
    else:
        try:
            procesar(
                args.input, args.config, args.output, args.batch_size,
                args.reanudar, args.max_fallos_lote, resumen,
            )
        except (ErrorDeConfiguracion, ErrorDeReanudacion) as e:
            codigo, error = 1, f"error de configuración: {e}"
        except ErrorDeEsquemaCSV as e:
            codigo, error = 2, f"error de esquema en el CSV: {e}"
        except ErrorAlInicializarPasos as e:
            codigo, error = 4, f"error en la prueba de arranque: {e}"
        except DemasiadosFallos as e:
            codigo, error = 5, f"corrida abortada: {e}"
        except Exception as e:
            codigo, error = 3, f"error inesperado: {type(e).__name__}: {e}"

    if error:
        _log_stdout(error)

    resumen["Estado"] = "OK" if codigo == 0 else f"ERROR (código {codigo})"
    resumen["Error"] = error
    resumen["Duración"] = _duracion((datetime.now() - inicio).total_seconds())
    memoria = _memoria_maxima_mb()
    resumen["Memoria máxima"] = f"{memoria} MB" if memoria is not None else None
    _escribir_resumen(args.resumen, resumen)
    return codigo


if __name__ == "__main__":
    sys.exit(main())
