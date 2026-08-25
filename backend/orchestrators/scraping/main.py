"""
Orquestador de scraping: dispara por reloj leyendo la tabla `schedule`.

El ejecutor es un stub. Ver README.md.
"""

import sys
import time
from datetime import datetime, timedelta

from lib.db_manager import crud
from lib.db_manager.database import SessionLocal, check_connection
from lib.joblog import JobLog, nombre_corrida_schedule

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

INTERVALO_SEGUNDOS = 60

# Menores a 24h: con un cooldown más largo, el job llegaría a su próxima ventana
# todavía en FINISHED y se saltearía un día entero.
COOLDOWN_OK = timedelta(hours=1)
COOLDOWN_INTERRUMPIDO = timedelta(hours=6)


def ejecutar(job, log: JobLog) -> None:
    """Stub. Acá va el despacho a `lib/scrapers/` según `job.service_s`."""
    log.warning("stub", detalle="todavía no hay scrapers portados; ver lib/scrapers/")
    time.sleep(5)


def ciclo() -> None:
    # Una sesión por ciclo: con REPEATABLE READ, una sesión eterna seguiría viendo
    # la foto del momento en que arrancó y nunca vería los schedules nuevos.
    with SessionLocal() as session:
        rearmados = crud.rearmar_schedules(session, COOLDOWN_OK, COOLDOWN_INTERRUMPIDO)
        session.commit()
        if rearmados:
            print(f"[{datetime.now():%Y-%m-%d %H:%M:%S}] {rearmados} schedule(s) rearmados", flush=True)

        job = crud.proximo_schedule(session)
        if job is None:
            return

        log = JobLog(
            "scraping",
            nombre_corrida_schedule(job.id_schedule),
            job=f"schedule:{job.id_schedule}",
            service=job.service_s,
        )

        crud.iniciar_schedule(session, job.id_schedule)
        session.commit()
        log.info("start")

        try:
            ejecutar(job, log)
        except Exception as e:
            # ERROR es terminal: no se rearma solo. El motivo queda en el log.
            log.error("fail", error=f"{type(e).__name__}: {e}", secs=log.segundos)
            crud.cerrar_schedule(session, job.id_schedule, "ERROR")
            session.commit()
            log.info("end", status="ERROR", secs=log.segundos)
            return

        crud.cerrar_schedule(session, job.id_schedule, "FINISHED")
        session.commit()
        log.info("end", status="FINISHED", secs=log.segundos)


def main() -> None:
    check_connection()

    # Con un solo worker, cualquier RUNNING al arrancar es de una corrida que
    # murió sin avisar. Sin esto la fila queda trabada para siempre.
    with SessionLocal() as session:
        colgados = crud.recuperar_schedules_colgados(session)
        session.commit()

    momento = f"{datetime.now():%Y-%m-%d %H:%M:%S}"
    print(f"[{momento}] orquestador de scraping arriba"
          f" ({colgados} corrida(s) colgada(s) marcadas INTERRUPTED)", flush=True)

    while True:
        try:
            ciclo()
        except Exception as e:
            # Un fallo del ciclo (la base caída) no puede matar el proceso.
            print(f"[{datetime.now():%Y-%m-%d %H:%M:%S}] error en el ciclo:"
                  f" {type(e).__name__}: {e}", flush=True)
        time.sleep(INTERVALO_SEGUNDOS)


if __name__ == "__main__":
    main()
