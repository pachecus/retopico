"""SCRIPT DE UNA SOLA VEZ — se borra cuando termine de correr, junto con las
tres funciones de `crud` (en `mensajes_escritura.py`) marcadas para eso: `mensajes_sin_idioma`,
`contar_mensajes_sin_idioma` y `guardar_idiomas`.

Rellena `language_m` en los mensajes de antes de que la detección se conectara
a la recolección. Desde que `Corrida.guardar()` clasifica al insertar, esto no
vuelve a hacer falta.

No vive en `lib/` porque no es librería: está acá porque el orquestador de
recolección es el único contenedor con `py3langid`, y su carpeta se copia a la raíz
de `/app`. La escritura la sigue haciendo `crud`.

    docker compose exec collection_orchestrator python backfill_idioma.py
    docker compose exec collection_orchestrator python backfill_idioma.py --limite 5000
    docker compose exec collection_orchestrator python backfill_idioma.py --lote 20000

Idempotente y reanudable: sólo mira `language_m IS NULL`, y cada lote commitea
por su cuenta. Los idiomas van sin restringir, con los 97 del modelo — el ruido
se filtra después por `language_probability_m`, que ya tiene índice y vista.
"""

import argparse
import sys
import time

from lib.db_manager import crud
from lib.db_manager.database import SessionLocal, check_connection
from lib.collectors import lang_detect

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

# Un lote grande amortiza el ida y vuelta a la base, pero se carga entero en
# memoria: son textos, no ids. 10.000 mensajes son unos pocos MB.
LOTE = 10_000


def clasificar_lote(filas: list) -> tuple[list[dict], int]:
    """`(lo que se puede escribir, cuántos no se pudieron)`.

    Los que el clasificador no resuelve no entran en la lista: quedan en NULL
    para que un clasificador mejor los pueda reintentar más adelante.
    """
    listos, sin_resolver = [], 0
    for fila in filas:
        idioma, probabilidad = lang_detect.detectar(fila.message_m)
        if idioma is None:
            sin_resolver += 1
            continue
        listos.append({
            "id_m": fila.id_m,
            "language_m": idioma,
            "language_probability_m": probabilidad,
        })
    return listos, sin_resolver


def correr(lote: int = LOTE, limite: int | None = None) -> None:
    """Recorre los mensajes sin idioma y los clasifica, de a lotes."""
    hay_clasificador, motivo = lang_detect.disponible()
    if not hay_clasificador:
        print(f"ERROR: no hay clasificador de idioma disponible ({motivo}).")
        print("       Se instala con `lib/collectors/requirements.txt`; si el")
        print("       contenedor es viejo, reconstruí la imagen.")
        raise SystemExit(1)

    check_connection()

    with SessionLocal() as session:
        pendientes = crud.contar_mensajes_sin_idioma(session)

    objetivo = pendientes if limite is None else min(limite, pendientes)
    print(f"{pendientes:,} mensaje(s) sin idioma; se van a procesar {objetivo:,}."
          .replace(",", "."))
    if objetivo == 0:
        return

    # El cursor no se reinicia entre lotes: los que no se pudieron resolver
    # siguen en NULL, así que sin avanzar el id se leerían para siempre.
    desde_id = 0
    procesados = escritos = sin_resolver = 0
    inicio = time.monotonic()

    while procesados < objetivo:
        cuantos = min(lote, objetivo - procesados)
        with SessionLocal() as session:
            filas = crud.mensajes_sin_idioma(session, cuantos, desde_id)
            if not filas:
                break

            listos, fallidos = clasificar_lote(filas)
            crud.guardar_idiomas(session, listos)
            session.commit()

        desde_id = filas[-1].id_m
        procesados += len(filas)
        escritos += len(listos)
        sin_resolver += fallidos

        transcurrido = time.monotonic() - inicio
        ritmo = procesados / transcurrido if transcurrido else 0
        print(f"  {procesados:>9,} / {objetivo:,}  "
              f"escritos={escritos:,}  sin_resolver={sin_resolver:,}  "
              f"{ritmo:,.0f} msg/s".replace(",", "."), flush=True)

    total = time.monotonic() - inicio
    def puntos(v):
        return f"{int(v):,}".replace(",", ".")

    print(f"\nListo en {total:.1f}s: {puntos(escritos)} clasificados, "
          f"{puntos(sin_resolver)} sin resolver (quedan en NULL para reintentar).")


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Asigna idioma a los mensajes que todavía no lo tienen.")
    parser.add_argument("--lote", type=int, default=LOTE,
                        help=f"mensajes por commit (default: {LOTE})")
    parser.add_argument("--limite", type=int, default=None,
                        help="procesar como máximo estos mensajes y salir; "
                             "sirve para probar antes de largar el corpus entero")
    args = parser.parse_args()
    correr(lote=args.lote, limite=args.limite)


if __name__ == "__main__":
    main()
