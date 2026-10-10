"""
Analiza el vocabulario que sobrevive a un pipeline de preprocesamiento: qué
tokens quedan en `message_versions` y cuáles tienen pinta de ruido que todavía
no se filtra. Sólo lee; no cambia pasos, listas ni datos.

Se corre a mano dentro del contenedor, no lo llama el orquestador:

    docker exec processing_orchestrator python analizar_vocabulario.py --id-pp 11 --cada 300

Imprime un resumen por categoría y deja un CSV con una fila por token. La
clasificación está en `lib/preprocessing/vocabulario.py`.
"""

import argparse
import csv
import sys
from pathlib import Path

from lib.db_manager import crud
from lib.db_manager.database import SessionLocal
from lib.preprocessing import from_db_steps, vocabulario

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

TAMAÑO_LOTE = 5000

COLUMNAS = ["token", "categoria", "ocurrencias", "mensajes", "pct_mensajes",
            "gemela", "caracteres", "ejemplo"]


def _n(valor: int) -> str:
    return f"{valor:,}".replace(",", ".")


def _lotes(id_pp: int, cada: int):
    """Los textos limpios del pipeline, de a lotes.

    Una sesión por lote y no una para toda la corrida: una sola sostendría la
    misma transacción de lectura durante minutos mientras el orquestador
    escribe sobre la misma tabla.
    """
    cursor = 0
    while True:
        with SessionLocal() as session:
            lote = crud.versiones_limpias_de_pipeline(session, id_pp, TAMAÑO_LOTE, cursor, cada)
        if not lote:
            return
        cursor = lote[-1].id_m
        yield [fila.clean_message_mv for fila in lote if fila.clean_message_mv is not None]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.strip().splitlines()[0])
    parser.add_argument("--id-pp", type=int, required=True, help="pipeline a analizar")
    parser.add_argument("--cada", type=int, default=1,
                        help="analizar 1 de cada N mensajes (default 1: todos)")
    parser.add_argument("--salida", type=Path,
                        help="CSV de salida (default exports/vocabulario_pp<id>.csv)")
    parser.add_argument("--min-ocurrencias", type=int, default=2,
                        help="el CSV deja afuera los tokens con menos ocurrencias (default 2)")
    parser.add_argument("--umbral-frecuente", type=float, default=1.0,
                        help="%% de mensajes desde el que un token es candidato a stopword (default 1)")
    args = parser.parse_args()
    if args.cada < 1:
        parser.error("--cada tiene que ser 1 o más")

    with SessionLocal() as session:
        encontrado = crud.obtener_pipeline_con_pasos(session, args.id_pp)
    if encontrado is None:
        print(f"No existe el pipeline id_pp={args.id_pp}.")
        return 1
    pipeline, pasos_db = encontrado
    pasos = from_db_steps(pasos_db)

    print(f"Pipeline {pipeline.id_pp}: {pipeline.name_pp}")
    conteo = vocabulario.Conteo()
    for textos in _lotes(args.id_pp, args.cada):
        vocabulario.contar(textos, conteo)
        print(f"  mensajes {_n(conteo.mensajes):>12}", flush=True)
    if conteo.mensajes == 0:
        print("El pipeline no tiene mensajes procesados.")
        return 1

    filas = vocabulario.clasificar(
        conteo,
        listas=vocabulario.listas_del_pipeline(pasos),
        espera_minusculas=vocabulario.pasa_a_minusculas(pasos),
        umbral_frecuente=args.umbral_frecuente / 100,
    )

    total = sum(conteo.ocurrencias.values())
    muestra = f" (1 de cada {args.cada})" if args.cada > 1 else ""
    print(f"\nMensajes: {_n(conteo.mensajes)}{muestra}, de los que {_n(conteo.vacios)} "
          f"quedaron vacíos · tokens: {_n(total)} · tokens distintos: {_n(len(filas))}\n")
    print(f"{'categoría':<13}{'distintos':>10}{'ocurrencias':>13}{'% tokens':>10}  más frecuentes")
    for grupo in vocabulario.resumen_por_categoria(filas):
        print(f"{grupo['categoria']:<13}{_n(grupo['tipos']):>10}{_n(grupo['ocurrencias']):>13}"
              f"{100 * grupo['ocurrencias'] / total:>9.2f}%  {' '.join(grupo['top'])}")
    print()
    for categoria, descripcion in vocabulario.CATEGORIAS.items():
        print(f"  {categoria}: {descripcion}")

    salida = args.salida or Path("exports") / f"vocabulario_pp{args.id_pp}.csv"
    salida.parent.mkdir(parents=True, exist_ok=True)
    escritas = [f for f in filas if f["ocurrencias"] >= args.min_ocurrencias]
    # utf-8-sig: el CSV es para abrirlo en Excel, que sin el BOM rompe las tildes.
    with salida.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=COLUMNAS)
        writer.writeheader()
        writer.writerows(escritas)
    print(f"\nCSV: {salida} ({_n(len(escritas))} tokens con {args.min_ocurrencias} "
          f"ocurrencias o más)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
