"""
Orquestador de scraping: dispara por reloj leyendo la tabla `schedule`.

El trabajo real lo hacen los scrapers de `lib/scrapers`; acá vive el ciclo.
Ver README.md.
"""

import sys
import time
from datetime import datetime, timedelta
from datetime import time as hora

from lib import scrapers
from lib.db_manager import crud
from lib.db_manager.database import SessionLocal, check_connection
from lib.joblog import JobLog, escribir_diagnostico, nombre_corrida_schedule

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

INTERVALO_SEGUNDOS = 60

# Cada cuánto, estando detenido, avisa y se fija si ya lo reactivaron.
INTERVALO_DETENIDO_SEGUNDOS = 30

# A esta hora arranca el día: todo lo que quedó cerrado vuelve a READY. ERROR no,
# que es lo que persiste una parada hasta que alguien la levante.
HORA_RESET = hora(0, 30)

# Hasta cuándo tiene sentido que un job arranque, contado desde su ventana. Pasada
# esa franja no arranca: reactivar tras una parada no relanza el día entero.
#
# Tiene que ser mayor que (HORA_RESET - la ventana más temprana), o ese job vence
# antes de que el reset lo habilite y no corre nunca.
MAX_EXECUTION_TIME = timedelta(hours=2)


def plazo_de(job) -> datetime:
    """Hasta cuándo puede correr este job: su ventana de hoy más la franja.

    El scraper lo chequea entre hilos y corta limpio. No es un kill: un corte a
    mitad de un commit dejaría la marca de agua sin sus mensajes.
    """
    ventana = datetime.combine(datetime.now().date(), job.window_start_time_s)
    return ventana + MAX_EXECUTION_TIME


def ejecutar(session, job, log: JobLog) -> None:
    """Despacha al scraper de la red del job.

    Por la red y no por `service_s`: ese se escribe a mano y es sólo una
    etiqueta, así que un schedule puede llamarse como quiera. Además evita que
    el nombre del job y la red discrepen y termine corriendo el scraper
    equivocado sobre los foros de otra.

    `obtener` lanza si no hay ninguno registrado, y eso es lo que se quiere: el
    job cierra en ERROR y se ve, en vez de darse por terminado sin haber corrido.
    """
    scraper = scrapers.obtener(job.red_social_1.name_sm)
    scraper(session, job.id_sm, log, plazo_de(job))


def ciclo() -> None:
    # Una sesión por ciclo: con REPEATABLE READ, una sesión eterna seguiría viendo
    # la foto del momento en que arrancó y nunca vería los schedules nuevos.
    with SessionLocal() as session:
        reseteados = crud.resetear_schedules(session, HORA_RESET)
        session.commit()
        if reseteados:
            print(f"[{datetime.now():%Y-%m-%d %H:%M:%S}] {reseteados} schedule(s) reseteados a READY", flush=True)

        job = crud.proximo_schedule(session, MAX_EXECUTION_TIME)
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
            ejecutar(session, job, log)
        except scrapers.ScraperInterrumpido as e:
            # No falló: lo cortó un límite propio, la cuota de la fuente o la
            # franja. INTERRUPTED vuelve solo a READY en el reset de las 00:30,
            # así que no hay que reactivarlo a mano todos los días.
            log.warning("interrupted", motivo=f"{type(e).__name__}: {e}",
                        secs=log.segundos)
            _cerrar(session, job.id_schedule, "INTERRUPTED", log)
            return
        except Exception as e:
            # ERROR es terminal: no se rearma solo. El motivo queda en el log.
            log.error("fail", error=f"{type(e).__name__}: {e}", secs=log.segundos)
            _cerrar(session, job.id_schedule, "ERROR", log)
            return

        _cerrar(session, job.id_schedule, "FINISHED", log)


def _cerrar(session, id_schedule: int, estado: str, log: JobLog) -> None:
    """Cierra el job en el estado dado.

    El rollback previo no es decorativo: si el scraper murió con la transacción
    rota, el UPDATE del cierre fallaría también y el schedule quedaría en
    RUNNING. Al arrancar de nuevo eso se lee como corrida colgada y dispara la
    parada total del sistema, por una causa que no es.
    """
    session.rollback()
    crud.cerrar_schedule(session, id_schedule, estado)
    session.commit()
    log.info("end", status=estado, secs=log.segundos)


def esperar_reactivacion(colgados: list[str]) -> None:
    """Bloquea hasta que no quede ningún schedule en ERROR.

    No termina el proceso: con `restart: unless-stopped` Docker lo levantaría,
    encontraría el mismo estado y volvería a parar, en loop.
    """
    detalle = ", ".join(colgados)
    while True:
        print(f"[{datetime.now():%Y-%m-%d %H:%M:%S}] DETENIDO por corrida colgada"
              f" ({detalle}). Reactivá desde el frontend.", flush=True)
        time.sleep(INTERVALO_DETENIDO_SEGUNDOS)
        with SessionLocal() as session:
            if not crud.hay_schedules_en_error(session):
                return


def main() -> None:
    check_connection()

    # Con un solo worker, cualquier RUNNING al arrancar es de una corrida que
    # murió sin avisar. Un scrape cortado pudo dejar marcas de agua adelantadas,
    # así que se para todo hasta que una persona lo revise.
    with SessionLocal() as session:
        colgados = crud.schedules_colgados(session)
        if colgados:
            detenidos = crud.detener_todo(session)
            session.commit()
            # Tarda cerca de un minuto por el detalle por foro. No molesta a
            # nadie: el sistema ya está parado esperando a una persona.
            reporte = escribir_diagnostico({
                "ts": datetime.now().isoformat(timespec="seconds"),
                "motivo": "corrida colgada al arrancar",
                "colgados": colgados,
                **crud.diagnostico(session),
            })

    momento = f"{datetime.now():%Y-%m-%d %H:%M:%S}"

    if colgados:
        print(f"[{momento}] PARADA: {len(colgados)} corrida(s) colgada(s);"
              f" {detenidos} schedule(s) a ERROR; reporte {reporte}", flush=True)
        esperar_reactivacion(colgados)
        print(f"[{datetime.now():%Y-%m-%d %H:%M:%S}] reactivado, retomando el ciclo",
              flush=True)
    else:
        print(f"[{momento}] orquestador de scraping arriba", flush=True)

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
