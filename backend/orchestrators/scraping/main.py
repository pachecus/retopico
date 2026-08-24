"""
Orquestador de scraping.

Corre por su cuenta, en su propio contenedor, y dispara **por reloj**: lee la
tabla `schedule`, se fija cuáles jobs llegaron a su hora y los ejecuta. No expone
puerto ni recibe pedidos — el frontend cambia la configuración a través de la
API, que la escribe en la base, y este proceso la lee en su próximo ciclo.
Ninguno de los dos necesita que el otro esté vivo.

El ejecutor todavía es un stub: los scrapers se portan a `lib/scrapers/` en otra
branch. Lo que sí está entero es el cableado — selección, lock, cierre, cooldown,
recuperación y logs.
"""

import sys
import time
from datetime import datetime, timedelta

from lib.db_manager import crud
from lib.db_manager.database import SessionLocal, check_connection
from lib.joblog import JobLog, nombre_corrida_schedule

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

# Cada cuánto despierta a mirar si hay algo para hacer.
INTERVALO_SEGUNDOS = 60

# Cuánto espera un job terminado antes de volver a quedar armado. Son constantes
# del módulo y no columnas de la base: si algún día distintos jobs necesitan
# cooldowns distintos, ahí sí habrá que subirlo al esquema.
#
# Tienen que ser MENORES A 24 HORAS. Con un cooldown más largo, el job llegaría a
# su próxima ventana todavía en FINISHED y se saltearía un día entero.
COOLDOWN_OK = timedelta(hours=1)
COOLDOWN_INTERRUMPIDO = timedelta(hours=6)


def ejecutar(job, log: JobLog) -> None:
    """Corre el scraper que le toca a este job.

    **Stub.** Cuando los scrapers estén portados, acá se despacha según
    `job.service_s` al módulo que corresponda en `lib/scrapers/`. Por ahora
    simula trabajo para que el ciclo se pueda ejercitar de punta a punta.
    """
    log.warning("stub", detalle="todavía no hay scrapers portados; ver lib/scrapers/")
    time.sleep(5)


def ciclo() -> None:
    """Un paso del orquestador. Sesión propia y corta a propósito.

    MariaDB usa REPEATABLE READ: una sesión que mantiene la transacción abierta
    sigue viendo la foto del momento en que empezó, así que un daemon con una
    sesión eterna nunca se enteraría de los schedules nuevos. Abrir y cerrar en
    cada ciclo evita el problema sin tener que pensarlo.
    """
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
            # Cualquier cosa no prevista cae acá y el job queda en ERROR, que es
            # terminal: no se rearma solo. El motivo va al log, que es el único
            # lugar donde queda desde que `last_error_s` salió del esquema.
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

    # Antes de mirar la cola, limpiar lo que quedó de una muerte anterior. Si el
    # contenedor se cayó a mitad de una corrida, esa fila quedó en RUNNING y
    # nadie la va a tocar nunca más: el orquestador sólo levanta las READY.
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
            # Un fallo del ciclo en sí (la base caída, por ejemplo) no puede
            # matar el proceso: se reporta y se reintenta en el próximo turno.
            print(f"[{datetime.now():%Y-%m-%d %H:%M:%S}] error en el ciclo:"
                  f" {type(e).__name__}: {e}", flush=True)
        time.sleep(INTERVALO_SEGUNDOS)


if __name__ == "__main__":
    main()
