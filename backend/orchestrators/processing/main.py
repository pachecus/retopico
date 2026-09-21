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
from lib.preprocessing import apply, from_db_steps

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

# Más corto que el de scraping: acá alguien encoló algo y está esperando verlo
# arrancar, no es un job nocturno.
INTERVALO_SEGUNDOS = 15

# Tamaño de lote para el backfill de preprocesamiento. Es una elección del
# ejecutor (ver README): ni `mensajes_para_run` ni `guardar_versiones_mensajes`
# lo fijan.
TAMAÑO_LOTE = 1000


def _ejecutar_preprocesamiento(run, log: JobLog, session) -> None:
    """`id_mdl IS NULL`: limpia texto con el pipeline de `run.id_pp` y guarda
    cada lote en `message_versions`. Implementa la receta del README:
    `apply()` no sabe nada de la base, `crud` es lo único que la toca.

    Pide el lote de nuevo a `crud.mensajes_para_run` en cada vuelta en vez de
    sostener un cursor (`yield_per`) entre commits: un cursor server-side no
    sobrevive al `session.commit()` de la vuelta anterior, y eso hacía que
    solo se procesara el primer lote. Como `mensajes_para_run` ya excluye lo
    que tiene `MessageVersion` para este pipeline, cada llamada después de un
    commit trae lo que falta, no lo mismo de antes.
    """
    _, pasos_db = crud.obtener_pipeline_con_pasos(session, run.id_pp)
    pasos = from_db_steps(pasos_db)

    procesados = 0
    while True:
        lote = crud.mensajes_para_run(session, run).limit(TAMAÑO_LOTE).all()
        if not lote:
            break

        versiones = [(m.id_m, apply(m.message_m, pasos)) for m in lote]
        crud.guardar_versiones_mensajes(session, run.id_pp, versiones)
        session.commit()  # un commit por lote, no uno por mensaje ni uno solo al final
        procesados += len(versiones)
        log.info("progreso", procesados=procesados, secs=log.segundos)

    log.info("preprocesamiento_completo", procesados=procesados)


def ejecutar(run, log: JobLog, session) -> None:
    """Despacha según el tipo de run (implícito por `id_mi`, ver README).

    Preprocesamiento (`id_mi IS NULL`) ya corre de verdad. Modelo sigue stub:
    bloqueado por `lib/nlp_processor`.
    """
    if run.id_mi is not None:
        corpus = run.snapshot_1.name_ss if run.snapshot_1 else "corpus completo"
        log.warning("stub", tipo="modelo", corpus=corpus,
                    detalle="todavía no existe lib/nlp_processor")
        time.sleep(5)
        return

    _ejecutar_preprocesamiento(run, log, session)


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
        nombre_instancia = f"{run.model_instance_1.name_mi} ({run.model_instance_1.name_mdl})" if run.model_instance_1 else "sin modelo"
        log.info(
            "start",
            corrida=run.desc_r or f"Tarea {run.id_r}",
            modelo=nombre_instancia,
            corpus=run.snapshot_1.name_ss if run.snapshot_1 else "corpus completo",
        )

        try:
            ejecutar(run, log, session)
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