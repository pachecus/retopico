"""
Orquestador de procesamiento: consume las tablas `evaluation` y `run` como
colas de trabajo.

Dos fases por run: preprocesamiento (siempre) y modelado (si `id_mi IS NOT NULL`).
Las evaluaciones se atienden antes que los runs (ver `ciclo`).
Ver README.md para el detalle de cada fase.
"""

import os
import sys
import time
from collections import defaultdict
from datetime import datetime
from pathlib import Path

from lib.db_manager import crud
from lib.db_manager.database import SessionLocal, check_connection
from lib.evaluation import EvaluationInput, error_result, evaluate, parse_topic_name, requirements
from lib.joblog import JobLog, nombre_corrida_run
from lib.nlp_processor.models import obtener_clase
from lib.preprocessing import apply, from_db_steps

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

# Más corto que el de scraping: acá alguien encoló algo y está esperando verlo
# arrancar, no es un job nocturno.
INTERVALO_SEGUNDOS = 15

# Tamaño de lote para el backfill de preprocesamiento. Es una elección del
# ejecutor (ver README): ni `mensajes_para_run` ni `guardar_versiones_mensajes`
# lo fijan.
TAMAÑO_LOTE = 1000

# Directorio donde se serializan los artefactos de modelos entrenados.
# Se crea en runtime igual que LOGS_DIR en lib/joblog: el volumen Docker
# se monta encima de la imagen y se llevaría puesto cualquier mkdir del build.
# Convención de nombre: modelo_{id_mi}.pkl — un archivo por instancia;
# el run de entrenamiento pisa el anterior de la misma instancia.
MODELOS_DIR = Path(os.getenv("MODELOS_DIR", "/app/modelos"))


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

    # El total no lo necesita el loop, lo necesita quien mira el progreso
    # (`joblog.summarize_progress`): sin él, la barra sabe cuántos van pero
    # no cuántos faltan. Contar sobre el corpus entero tarda unos segundos,
    # una vez por run.
    log.info("preprocessing_start", pending=crud.mensajes_para_run(session, run).count())

    procesados = 0
    while True:
        lote = crud.mensajes_para_run(session, run).limit(TAMAÑO_LOTE).all()
        if not lote:
            break

        versiones = []
        for m in lote:
            versiones.append((m.id_m, apply(m.message_m, pasos)))
            # El progreso sale recién al cerrar un lote de TAMAÑO_LOTE, y con un
            # paso lento (un LLM en CPU) eso puede tardar horas: sin esta línea
            # una corrida viva no se distingue de una colgada. Los `secs`
            # incluyen la carga de modelos, que los pasos hacen en el primer uso.
            if procesados == 0 and len(versiones) == 1:
                log.info("primer_mensaje", secs=log.segundos)

        crud.guardar_versiones_mensajes(session, run.id_pp, versiones)
        session.commit()  # un commit por lote, no uno por mensaje ni uno solo al final
        procesados += len(versiones)
        log.info("progreso", procesados=procesados, secs=log.segundos)

    log.info("preprocesamiento_completo", procesados=procesados)


def _ejecutar_modelo(run, log: JobLog, session) -> None:
    """Entrena o infiere con el modelo de tópicos asociado al run.

    La rama se decide por `run.is_training_r`:

    - `True`  → fit() sobre los textos limpios del run, serializa el artefacto
                 a `MODELOS_DIR/modelo_{id_mi}.pkl`, luego transform() y persiste
                 los resultados en `dynamic_topics`, `message_dt` y `thread_dt`.
    - `False` → carga el artefacto ya entrenado y solo hace transform().

    El mapa `topic_id_local -> id_dt` se construye a partir del orden de
    inserción de `guardar_topicos`: el i-ésimo id_dt corresponde al tópico i.
    """
    mi = run.model_instance_1
    name_mdl = mi.model_1.name_mdl
    hiperparams = mi.params_mi or {}
    ruta_pkl = MODELOS_DIR / f"modelo_{run.id_mi}.pkl"

    # ── Cargar corpus limpio ─────────────────────────────────────────────────
    rows = crud.mensajes_limpios_para_run(session, run).all()
    if not rows:
        log.warning("modelo_sin_corpus",
                    detalle="No hay textos limpios para este run/pipeline/scope.")
        return

    ids   = [r.id_m for r in rows]
    texts = [r.clean_message_mv for r in rows]
    log.info("corpus_cargado", documentos=len(texts), nombre_mdl=name_mdl)

    # ── Instanciar y entrenar / cargar ───────────────────────────────────────
    ModelClass = obtener_clase(name_mdl)

    if run.is_training_r:
        log.info("entrenamiento_inicio", K=hiperparams.get("num_topics", "default"))
        modelo = ModelClass(**hiperparams, log=log)
        modelo.fit(texts, ids=ids)
        MODELOS_DIR.mkdir(parents=True, exist_ok=True)
        modelo.save(ruta_pkl)
        log.info("modelo_guardado", ruta=str(ruta_pkl))
    else:
        if not ruta_pkl.exists():
            raise FileNotFoundError(
                f"No hay artefacto entrenado para la instancia {run.id_mi} "
                f"en {ruta_pkl}. Primero hay que correr un run de entrenamiento."
            )
        log.info("modelo_cargando", ruta=str(ruta_pkl))
        modelo = ModelClass.load(ruta_pkl, log=log)

    # ── Inferencia ───────────────────────────────────────────────────────────
    p_zd = modelo.transform(texts, ids=ids)  # shape: (n_docs, n_topics)
    topicos = modelo.get_topics()
    log.info("inferencia_completa",
             documentos=len(texts), topicos=len(topicos), secs=log.segundos)

    # ── Persistencia ─────────────────────────────────────────────────────────
    # Siempre guardamos los tópicos bajo el id_r actual (sea entrenamiento o inferencia).
    # Esto aísla los resultados de esta corrida para que los runs
    # no pisen sus históricos en message_dt.
    ids_dt = crud.guardar_topicos(session, run.id_r, topicos)

    if len(ids_dt) != p_zd.shape[1]:
        raise ValueError(
            f"Se guardaron {len(ids_dt)} tópicos pero el "
            f"modelo transformó con {p_zd.shape[1]}. Artefacto inconsistente."
        )

    # Asignaciones mensaje → tópico: solo el tópico más probable por mensaje
    # (argmax de cada fila). Guardar toda la matriz sería O(docs × topics) filas.
    asig_mensajes = [
        (ids[i], ids_dt[int(p_zd[i].argmax())], float(p_zd[i].max()))
        for i in range(len(ids))
    ]
    crud.guardar_asignaciones_mensajes(session, asig_mensajes)

    # Asignaciones hilo → tópico: promedio de probabilidades de sus mensajes,
    # calculado acá para que el CRUD solo inserte.
    # Necesita saber a qué hilo pertenece cada mensaje.
    id_m_a_id_t = crud.hilos_de_mensajes(session, ids)
    acum: dict[tuple[int, int], list[float]] = defaultdict(list)
    mensajes_por_hilo: dict[int, int] = defaultdict(int)
    for id_m, id_dt, prob in asig_mensajes:
        id_t = id_m_a_id_t.get(id_m)
        if id_t is not None:
            acum[(id_t, id_dt)].append(prob)
            mensajes_por_hilo[id_t] += 1

    asig_hilos = [
        (id_t, id_dt, sum(probs) / mensajes_por_hilo[id_t])
        for (id_t, id_dt), probs in acum.items()
    ]
    crud.guardar_asignaciones_hilos(session, asig_hilos)
    session.commit()

    log.info("resultados_guardados",
             asig_mensajes=len(asig_mensajes), asig_hilos=len(asig_hilos),
             secs=log.segundos)


def ejecutar(run, log: JobLog, session) -> None:
    """Despacha según el tipo de run (implícito por `id_mi`, ver README).

    El preprocesamiento siempre corre. Si el run tiene modelo asociado
    (`id_mi IS NOT NULL`), se ejecuta también la fase de modelado.
    """
    _ejecutar_preprocesamiento(run, log, session)

    if run.id_mi is not None:
        _ejecutar_modelo(run, log, session)


def _load_evaluation_input(run, requires: frozenset[str], session) -> EvaluationInput:
    """Arma la entrada del método con `crud`, cargando sólo lo que pidió."""
    data = EvaluationInput(id_r=run.id_r)
    if "topics" in requires:
        data.topics = {
            t.id_dt: parse_topic_name(t.name_dt)
            for t in crud.topics_of_run(session, run.id_r)
        }
    if "assignments" in requires:
        data.assignments = crud.topic_assignments(session, run.id_r)
    if "texts" in requires:
        data.texts = {
            r.id_m: r.clean_message_mv
            for r in crud.mensajes_limpios_para_run(session, run).all()
        }
    if "source_counts" in requires:
        data.source_counts = crud.topic_counts_by_source(session, run.id_r)
    if "embeddings" in requires:
        # `embedding_mv` existe pero ningún pipeline lo calcula todavía.
        raise NotImplementedError("Todavía no hay embeddings calculados para evaluar")
    return data


def _evaluation_cycle(ev, session) -> None:
    """Corre una evaluación de punta a punta: toma, carga, evalúa y cierra.

    Mismo esquema que el de runs: RUNNING hace de lock, y cualquier excepción
    cierra en ERROR. El motivo queda en el log y también en `results_ev`, para
    que la página lo muestre sin ir a buscar el log.
    """
    key = ev.evaluation_method_1.name_em
    id_r, id_em = ev.id_r, ev.id_em
    log = JobLog("processing", f"evaluation_{id_r}_{id_em}",
                 job=f"evaluation:{id_r}:{id_em}", method=key)

    crud.start_evaluation(session, id_r, id_em)
    session.commit()
    log.info("start", run=id_r, method=key)

    try:
        run = crud.obtener_run(session, id_r)
        requires = requirements(key)
        data = _load_evaluation_input(run, requires, session)
        log.info("input_loaded",
                 **{campo: len(getattr(data, campo)) for campo in sorted(requires)},
                 secs=log.segundos)
        results = evaluate(key, data)
    except Exception as e:
        error = f"{type(e).__name__}: {e}"
        log.error("fail", error=error, secs=log.segundos)
        session.rollback()
        crud.close_evaluation(session, id_r, id_em, "ERROR", error_result(key, error))
        session.commit()
        log.info("end", status="ERROR", secs=log.segundos)
        return

    crud.close_evaluation(session, id_r, id_em, "FINISHED", results)
    session.commit()
    log.info("end", status="FINISHED", resultado=results["global"], secs=log.segundos)


def ciclo() -> None:
    # Una sesión por ciclo: con REPEATABLE READ, una sesión eterna seguiría viendo
    # la foto del momento en que arrancó y nunca vería los runs nuevos.
    with SessionLocal() as session:
        # Evaluaciones primero: tardan segundos y del otro lado hay alguien
        # mirando la página. Detrás de un run de horas quedarían colgadas.
        ev = crud.next_evaluation(session)
        if ev is not None:
            _evaluation_cycle(ev, session)
            return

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
        nombre_instancia = (
            f"{run.model_instance_1.name_mi} ({run.model_instance_1.model_1.name_mdl})"
            if run.model_instance_1 else "sin modelo"
        )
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
            session.rollback()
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
        evaluaciones_colgadas = crud.recover_hung_evaluations(session)
        session.commit()

    momento = f"{datetime.now():%Y-%m-%d %H:%M:%S}"
    print(f"[{momento}] orquestador de procesamiento arriba"
          f" ({colgados} corrida(s) y {evaluaciones_colgadas} evaluación(es)"
          f" colgada(s) marcadas INTERRUPTED)", flush=True)

    while True:
        try:
            ciclo()
        except Exception as e:
            print(f"[{datetime.now():%Y-%m-%d %H:%M:%S}] error en el ciclo:"
                  f" {type(e).__name__}: {e}", flush=True)
        time.sleep(INTERVALO_SEGUNDOS)


if __name__ == "__main__":
    main()