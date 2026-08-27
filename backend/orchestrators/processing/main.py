"""
Orquestador de procesamiento: consume la tabla `run` como cola de trabajo.

El ejecutor es un stub. Ver README.md.
"""

import sys
import time
from datetime import datetime

from lib.db_manager import crud
from lib.db_manager.database import SessionLocal, check_connection
from lib.joblog import JobLog, nombre_corrida_run

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

# Más corto que el de scraping: acá alguien encoló algo y está esperando verlo
# arrancar, no es un job nocturno.
INTERVALO_SEGUNDOS = 15


def ejecutar(run, log: JobLog) -> None:
    """Stub. Acá va el despacho a `lib/nlp_processor` según el tipo de run."""
    tipo = "preprocesamiento" if run.id_mdl is None else "modelo"
    corpus = run.snapshot_1.name_ss if run.snapshot_1 else "corpus completo"
    log.warning("stub", tipo=tipo, corpus=corpus,
                detalle="todavía no existe lib/nlp_processor")
    time.sleep(5)


def ciclo() -> None:
    # Una sesión por ciclo: con REPEATABLE READ, una sesión eterna seguiría viendo
    # la foto del momento en que arrancó y nunca vería los runs nuevos.
    with SessionLocal() as session:
        run = crud.proximo_run(session)
        if run is None:
            return

        # Nombres y no ids: el log lo lee una persona desde el frontend.
        log = JobLog(
            "processing",
            nombre_corrida_run(run.id_r),
            job=f"run:{run.id_r}",
            pipeline=run.preprocessing_pipeline_1.name_pp if run.preprocessing_pipeline_1 else None,
        )

        crud.iniciar_run(session, run.id_r)
        session.commit()
        log.info(
            "start",
            corrida=run.desc_r or f"Tarea {run.id_r}",
            modelo=run.model_1.name_mdl if run.model_1 else "sin modelo",
            corpus=run.snapshot_1.name_ss if run.snapshot_1 else "corpus completo",
        )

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

    # Con un solo worker, cualquier RUNNING al arrancar es de una corrida que
    # murió sin avisar. Pesa más acá: una corrida de modelo dura horas.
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
