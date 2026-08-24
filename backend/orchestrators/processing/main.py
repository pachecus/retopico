"""
Orquestador de procesamiento.

Corre por su cuenta, en su propio contenedor, y dispara **por demanda**: la tabla
`run` es su cola de trabajo. La API inserta una fila en READY cuando el usuario
encola una corrida desde el frontend, y este proceso levanta la primera que
encuentre. No expone puerto ni recibe pedidos.

Se encarga de preprocesamiento, modelos de tópicos y evaluación. El ejecutor
todavía es un stub: `lib/nlp_processor` no existe. Lo que sí está entero es el
cableado — cola, lock, cierre, recuperación y logs.
"""

import sys
import time
from datetime import datetime

from lib.db_manager import crud
from lib.db_manager.database import SessionLocal, check_connection
from lib.joblog import JobLog, nombre_corrida_run

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

# Más corto que el de scraping: acá alguien encoló algo desde el frontend y está
# esperando verlo arrancar, no es un job nocturno.
INTERVALO_SEGUNDOS = 15

# Sin cooldowns: un run es de un solo uso. No vuelve a READY porque no es
# recurrente — si hay que correrlo de nuevo, se encola otro.


def ejecutar(run, log: JobLog) -> None:
    """Corre lo que pida este run.

    **Stub.** Cuando `lib/nlp_processor` exista, acá se despacha según el tipo de
    run, que es implícito: `id_mdl IS NULL` es una corrida de sólo
    preprocesamiento, con valor es una corrida de modelo. `id_ss` dice contra qué
    snapshot corre (en NULL, contra todo el corpus) y `params_r` lleva el resto,
    incluido el rango de fechas.
    """
    tipo = "preprocesamiento" if run.id_mdl is None else "modelo"
    corpus = "corpus completo" if run.id_ss is None else f"snapshot:{run.id_ss}"
    log.warning("stub", tipo=tipo, corpus=corpus,
                detalle="todavía no existe lib/nlp_processor")
    time.sleep(5)


def ciclo() -> None:
    """Un paso del orquestador. Sesión propia y corta a propósito.

    MariaDB usa REPEATABLE READ: una sesión que mantiene la transacción abierta
    sigue viendo la foto del momento en que empezó, así que un daemon con una
    sesión eterna nunca vería los runs nuevos. Es un caso especialmente fácil de
    sufrir acá, donde lo único que hace el proceso es esperar filas nuevas.
    """
    with SessionLocal() as session:
        run = crud.proximo_run(session)
        if run is None:
            return

        log = JobLog(
            "processing",
            nombre_corrida_run(run.id_r),
            job=f"run:{run.id_r}",
            pipeline=run.id_pp,
        )

        crud.iniciar_run(session, run.id_r)
        session.commit()
        log.info("start", model=run.id_mdl, snapshot=run.id_ss)

        try:
            ejecutar(run, log)
        except Exception as e:
            log.error("fail", error=f"{type(e).__name__}: {e}", secs=log.segundos)
            crud.cerrar_run(session, run.id_r, "ERROR")
            session.commit()
            log.info("end", status="ERROR", secs=log.segundos)
            return

        crud.cerrar_run(session, run.id_r, "FINISHED")
        session.commit()
        log.info("end", status="FINISHED", secs=log.segundos)


def main() -> None:
    check_connection()

    # Igual que en scraping: si el contenedor murió a mitad de una corrida, esa
    # fila quedó en RUNNING y nadie la va a tocar. Acá pesa más todavía, porque
    # una corrida de modelo puede durar horas y las chances de que la agarre un
    # reinicio son mucho más altas.
    with SessionLocal() as session:
        colgados = crud.recuperar_runs_colgados(session)
        session.commit()

    momento = f"{datetime.now():%Y-%m-%d %H:%M:%S}"
    print(f"[{momento}] orquestador de procesamiento arriba"
          f" ({colgados} corrida(s) colgada(s) marcadas INTERRUPTED)", flush=True)

    while True:
        try:
            ciclo()
        except Exception as e:
            print(f"[{datetime.now():%Y-%m-%d %H:%M:%S}] error en el ciclo:"
                  f" {type(e).__name__}: {e}", flush=True)
        time.sleep(INTERVALO_SEGUNDOS)


if __name__ == "__main__":
    main()
