"""
Ejecutor del cluster de modelos de tópicos: corre un modelo de `lib.nlp_processor`
sobre un CSV de textos ya preprocesados, con un archivo de configuración en vez del
catálogo de la base. Pensado para el cluster, donde no hay base, API ni frontend.

Es el análogo en el cluster de `_ejecutar_modelo` en `orchestrators/processing`, y usa
la misma función (`ejecutar_modelo`), así que un modelo da lo mismo por los dos
caminos. Lo que cambia es de dónde salen los textos (un CSV) y adónde va el
resultado (una carpeta, ver `lib/resultado_modelo/__init__.py`), que después se importa
en la base.

En modo `unidad: hilo` (por defecto en LDA), `ejecutar_modelo` agrupa internamente los
mensajes por `id_t` y expande el tópico y score de cada hilo a sus mensajes (`id_m`),
de modo que `assignments.csv` y el importador de la API operan siempre sobre `id_m`.

Módulos (no es un paquete; `run.sh` invoca este archivo como script):
- `config.py`: el YAML (`modelo:` y `run:`).
- `csv_io.py`: la lectura del CSV.

Ver README.md para el formato de entrada y salida y los códigos de salida.
"""

import os
import platform
import socket
import sys
from argparse import ArgumentParser, Namespace
from dataclasses import replace
from datetime import datetime
from importlib import metadata
from pathlib import Path

from config import ErrorDeConfiguracion, cargar_config, metadata_run
from csv_io import COLUMNA_TEXTO_DEFAULT, ErrorDeEsquemaCSV, leer_corpus
from lib.joblog import JobLog
from lib.nlp_processor import SentenceTransformerEncoder, ejecutar_modelo
from lib.resultado_modelo import NOMBRE_MANIFIESTO, escribir_salida

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

# Versiones que se anotan en el manifiesto: sirven para saber con qué se produjo un
# resultado y para cargar el modelo después en un entorno igual.
PAQUETES = (
    "numpy", "bitermplus", "bertopic", "sentence-transformers", "transformers",
    "torch", "umap-learn", "hdbscan", "scikit-learn", "gensim",
)


class ErrorDeSalidaExistente(Exception):
    """La carpeta de salida ya tiene un resultado completo. Exit code 1."""


def _momento() -> str:
    return f"{datetime.now():%Y-%m-%d %H:%M:%S}"


def _log_stdout(mensaje: str) -> None:
    print(f"[{_momento()}] {mensaje}", flush=True)


def _versiones() -> dict[str, str | None]:
    versiones: dict[str, str | None] = {"python": platform.python_version()}
    for paquete in PAQUETES:
        try:
            versiones[paquete] = metadata.version(paquete)
        except metadata.PackageNotFoundError:
            versiones[paquete] = None
    return versiones


def _hilos(argumento: int | None) -> int | None:
    """Hilos de torch (embeddings y LLM): el argumento, o los núcleos que SLURM le
    dio al job. Más hilos que núcleos asignados solo los hace competir entre sí."""
    if argumento is not None:
        return argumento
    slurm = os.environ.get("SLURM_CPUS_PER_TASK")
    return int(slurm) if slurm and slurm.isdigit() else None


def _nombre_corrida(nombre_modelo: str) -> str:
    base = "".join(c if c.isalnum() or c in "_-" else "_" for c in nombre_modelo)
    return f"{base}_{datetime.now():%Y%m%d_%H%M%S}"


def procesar(args: Namespace) -> Path:
    config, config_data = cargar_config(args.config)
    ext = getattr(config.clase, "EXTENSION_ARTEFACTO", ".pkl")

    if config.entrenar:
        ruta_artefacto = args.salida / f"modelo{ext}"
    else:
        if args.modelo_entrenado is None:
            raise ErrorDeConfiguracion(
                "'modelo.entrenar' es false: hace falta --modelo-entrenado con la ruta del "
                "modelo que se va a usar."
            )
        ruta_artefacto = args.modelo_entrenado
        if not ruta_artefacto.exists():
            raise ErrorDeConfiguracion(f"No existe el modelo entrenado {ruta_artefacto}.")

    if (args.salida / NOMBRE_MANIFIESTO).exists() and not args.sobrescribir:
        raise ErrorDeSalidaExistente(
            f"{args.salida} ya tiene un resultado completo. Usar otra carpeta, o "
            "--sobrescribir para reemplazarlo."
        )
    # Con --sobrescribir, el manifiesto viejo se saca antes de empezar: si esta
    # corrida falla a mitad, la carpeta no tiene que seguir pareciendo completa
    # (el modelo entrenado ya puede ser el nuevo).
    (args.salida / NOMBRE_MANIFIESTO).unlink(missing_ok=True)

    directorio_embeddings = args.embeddings or (args.salida / "embeddings")
    hilos = _hilos(args.hilos)
    run = metadata_run(config_data)

    log = JobLog(
        "cluster_modeling",
        _nombre_corrida(config.nombre),
        modelo=config.nombre,
        entrada=str(args.input),
        salida=str(args.salida),
        run=run or None,
    )
    log.info(
        "start", host=socket.gethostname(), entrenar=config.entrenar, id_mi=config.id_mi,
        unidad=config.ejecucion.unidad, hiperparametros=config.hiperparametros, hilos=hilos,
        embeddings=config.ejecucion.embeddings.modelo if config.ejecucion.embeddings else None,
    )
    inicio = datetime.now()

    corpus = leer_corpus(args.input, args.columna_texto, log, unidad=config.ejecucion.unidad)
    log.info(
        "corpus_cargado", documentos=len(corpus.ids), unidad=config.ejecucion.unidad,
        filas_leidas=corpus.filas_leidas, omitidos_vacios=corpus.omitidos_vacios,
        filas_malformadas=corpus.filas_malformadas,
    )

    def crear_encoder(cfg):
        return SentenceTransformerEncoder(
            cfg.modelo, normalizar=cfg.normalizar, max_seq_length=cfg.max_seq_length,
            batch_size=cfg.batch_size, hilos=hilos, largos=cfg.largos,
        )

    # Los hilos de la máquina mandan sobre los que traiga la instancia: en el
    # cluster tienen que coincidir con los núcleos pedidos a SLURM.
    ejecucion = config.ejecucion
    if hilos is not None:
        ejecucion = replace(ejecucion, carga=replace(ejecucion.carga, hilos=hilos))

    args.salida.mkdir(parents=True, exist_ok=True)
    resultado = ejecutar_modelo(
        config.clase, config.hiperparametros, corpus.textos, corpus.ids,
        ids_hilo=corpus.ids_hilo,
        entrenar=config.entrenar, ruta_artefacto=ruta_artefacto, config=ejecucion,
        directorio_embeddings=directorio_embeddings,
        compartir_embeddings=args.embeddings_compartidos, crear_encoder=crear_encoder, log=log,
    )

    fin = datetime.now()
    asig = resultado.asignaciones
    ruta = escribir_salida(
        args.salida, resultado.topicos, asig.ids, asig.topic_idx, asig.scores,
        manifiesto={
            "run": run,
            "modelo": {
                "nombre": config.nombre, "id_mi": config.id_mi, "entrenar": config.entrenar,
                "params": config.params, "artefacto": str(ruta_artefacto),
            },
            "entrada": {
                "csv": str(args.input), "columna_texto": args.columna_texto,
                "unidad": config.ejecucion.unidad,
                "filas_leidas": corpus.filas_leidas, "omitidos_vacios": corpus.omitidos_vacios,
                "filas_malformadas": corpus.filas_malformadas,
            },
            "embeddings": str(directorio_embeddings) if config.ejecucion.embeddings else None,
            "embeddings_compartidos": args.embeddings_compartidos,
            "host": socket.gethostname(),
            "hilos": hilos,
            "versiones": _versiones(),
            "inicio": inicio.isoformat(timespec="seconds"),
            "fin": fin.isoformat(timespec="seconds"),
            "segundos": round((fin - inicio).total_seconds(), 1),
        },
    )
    log.info("resultado_escrito", manifiesto=str(ruta), documentos=len(asig),
             topicos=len(resultado.topicos), secs=log.segundos)
    return ruta


def _parse_args(argv: list[str]) -> Namespace:
    parser = ArgumentParser(description="Ejecutor del cluster de modelos de tópicos, sin base de datos.")
    parser.add_argument(
        "--input",
        required=True,
        type=Path,
        help="CSV con id_m (y id_t si unidad=hilo) y los textos preprocesados.",
    )
    parser.add_argument("--config", required=True, type=Path, help="YAML con el bloque 'modelo:'.")
    parser.add_argument("--salida", required=True, type=Path, help="Carpeta donde queda el resultado.")
    parser.add_argument("--columna-texto", default=COLUMNA_TEXTO_DEFAULT,
                        help=f"Columna del CSV con el texto (por defecto {COLUMNA_TEXTO_DEFAULT}).")
    parser.add_argument("--embeddings", type=Path, default=None,
                        help="Carpeta de los embeddings (por defecto <salida>/embeddings). "
                             "Si ya tiene el cálculo, se reutiliza; si está a medias, se retoma.")
    parser.add_argument("--embeddings-compartidos", action="store_true",
                        help="--embeddings es una carpeta común a varias corridas: cada cálculo va "
                             "a un subdirectorio por modelo y textos, y las corridas que embeben lo "
                             "mismo lo calculan una sola vez. No lanzar a la vez dos que lo comparten.")
    parser.add_argument("--modelo-entrenado", type=Path, default=None,
                        help="Modelo a usar cuando 'modelo.entrenar' es false.")
    parser.add_argument("--hilos", type=int, default=None,
                        help="Hilos de torch para los embeddings y el LLM (por defecto "
                             "SLURM_CPUS_PER_TASK).")
    parser.add_argument("--sobrescribir", action="store_true",
                        help="Reemplazar un resultado completo que ya esté en --salida.")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse_args(argv if argv is not None else sys.argv[1:])

    if not args.input.is_file():
        _log_stdout(f"error: no se encontró el CSV de entrada: {args.input}")
        return 2
    if args.hilos is not None and args.hilos < 1:
        _log_stdout(f"error: --hilos tiene que ser al menos 1 (recibido: {args.hilos})")
        return 1

    try:
        ruta = procesar(args)
    except (ErrorDeConfiguracion, ErrorDeSalidaExistente) as e:
        _log_stdout(f"error de configuración: {e}")
        return 1
    except ErrorDeEsquemaCSV as e:
        _log_stdout(f"error en el CSV: {e}")
        return 2
    except Exception as e:
        _log_stdout(f"error inesperado: {type(e).__name__}: {e}")
        return 3

    _log_stdout(f"resultado completo en {ruta.parent}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
