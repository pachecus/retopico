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
from datetime import datetime
from pathlib import Path

from lib.db_manager import crud
from lib.db_manager.database import SessionLocal, check_connection
from lib.db_manager.models import Message
from lib.evaluation import EvaluationInput, build_topic, error_result, evaluate, requirements
from lib.joblog import JobLog, nombre_corrida_run
from lib.nlp_processor import ejecutar_modelo, ruta_artefacto, separar_config
from lib.nlp_processor.models import obtener_clase
from lib.preprocessing import apply, from_db_steps
from lib.dominio.estados import ERROR, FINISHED

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

# Más corto que el de recolección: acá alguien encoló algo y está esperando verlo
# arrancar, no es un job nocturno.
INTERVALO_SEGUNDOS = 15

# Tamaño de lote para el backfill de preprocesamiento. Es una elección del
# ejecutor (ver README): ni `mensajes_para_run` ni `guardar_versiones_mensajes`
# lo fijan.
TAMAÑO_LOTE = 1000

# Directorio donde se serializan los artefactos de modelos entrenados.
# Se crea en runtime igual que LOGS_DIR en lib/joblog: el volumen Docker
# se monta encima de la imagen y se llevaría puesto cualquier mkdir del build.
# Convención de nombre: modelo_{id_mi} más la extensión de la clase (`.pkl`, o
# un directorio para BERTopic y el ETM) — uno por instancia; el run de
# entrenamiento pisa el anterior de la misma instancia. Los embeddings van en
# `embeddings/<modelo>_<huella>/`, uno por modelo de embeddings y textos: los runs
# que embeben lo mismo (las tareas de una grilla) los calculan una sola vez. Este
# orquestador corre los runs de a uno, así que dos nunca calculan el mismo a la vez.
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

    Desde el segundo lote, además, la búsqueda arranca después del último
    `id_m` del lote anterior. Trae los mismos mensajes que sin ese filtro: el
    lote eran los primeros pendientes en orden de `id_m`, y quedaron todos
    guardados, así que no hay pendientes antes del último. Lo que cambia es el
    costo: sin el filtro, cada búsqueda vuelve a recorrer lo ya procesado y, en
    un run sin snapshot, la base llega a recorrer la tabla desde el primer
    mensaje (de 3 a 18 s por lote para una semana, medido en noviembre de 2026).
    """
    id_pp = run.id_pp
    _, pasos_db = crud.obtener_pipeline_con_pasos(session, id_pp)
    pasos = from_db_steps(pasos_db)

    # El total no lo necesita el loop, lo necesita quien mira el progreso
    # (`joblog.summarize_progress`): sin él, la barra sabe cuántos van pero
    # no cuántos faltan. Contar sobre el corpus entero tarda unos segundos,
    # una vez por run.
    log.info("preprocessing_start", pending=crud.mensajes_para_run(session, run).count())

    procesados = 0
    ultimo_id_m = None
    while True:
        pendientes = crud.mensajes_para_run(session, run)
        if ultimo_id_m is not None:
            pendientes = pendientes.filter(Message.id_m > ultimo_id_m)
        lote = pendientes.limit(TAMAÑO_LOTE).all()
        if not lote:
            break
        ultimo_id_m = lote[-1].id_m

        pares = [(m.id_m, m.message_m) for m in lote]
        # Cierra la transacción de lectura y devuelve la conexión al pool antes
        # de procesar el lote (un paso con LLM en CPU puede tardar horas).
        session.commit()

        versiones = []
        for id_m, texto in pares:
            versiones.append((id_m, apply(texto, pasos)))
            # El progreso sale recién al cerrar un lote de TAMAÑO_LOTE, y con un
            # paso lento (un LLM en CPU) eso puede tardar horas: sin esta línea
            # una corrida viva no se distingue de una colgada. Los `secs`
            # incluyen la carga de modelos, que los pasos hacen en el primer uso.
            if procesados == 0 and len(versiones) == 1:
                log.info("primer_mensaje", secs=log.segundos)

        crud.guardar_versiones_mensajes(session, id_pp, versiones)
        session.commit()  # un commit por lote, no uno por mensaje ni uno solo al final
        procesados += len(versiones)
        log.info("progreso", procesados=procesados, secs=log.segundos)

    session.commit()
    log.info("preprocesamiento_completo", procesados=procesados)


def _ejecutar_modelo(run, log: JobLog, session) -> None:
    """Entrena o infiere con el modelo de tópicos asociado al run.

    La rama se decide por `run.is_training_r`:

    - `True`  → entrena con los textos limpios del run, serializa el artefacto
                 a `MODELOS_DIR/modelo_{id_mi}` y guarda los resultados en
                 `dynamic_topics`, `message_dt` y `thread_dt`.
    - `False` → carga el artefacto ya entrenado y solo infiere.

    Qué le hace el modelo a los textos lo resuelve `ejecutar_modelo`, de
    `lib.nlp_processor`, que no sabe nada de la base: acá solo se leen los textos
    y se guarda el resultado.

    Los `params_mi` de la instancia se dividen en hiperparámetros del algoritmo y
    configuración de ejecución (`separar_config`). Con `derivar_hilos` en falso no
    se calcula `thread_dt`.

    Las asignaciones se asocian a los tópicos por el índice que usa el modelo, con
    el mapa que devuelve `guardar_topicos`, no por posición.
    """
    # Los ids se leen antes de cerrar la sesión (más abajo): después el objeto
    # queda desconectado y leerlos fallaría.
    id_r = run.id_r
    id_mi = run.id_mi
    is_training = run.is_training_r

    mi = run.model_instance_1
    name_mdl = mi.model_1.name_mdl
    clase = obtener_clase(name_mdl)
    hiperparams, config = separar_config(mi.params_mi)
    ruta = ruta_artefacto(MODELOS_DIR, id_mi, clase)

    entrenamiento = mi.training_run_1
    if not is_training and not ruta.exists() and entrenamiento and crud.es_run_de_cluster(entrenamiento):
        # El import del resultado no trae el modelo: se trae aparte.
        raise FileNotFoundError(
            f"La instancia {id_mi} se entrenó en el cluster (tarea "
            f"{entrenamiento.id_r}) y su modelo no está acá. Traelo desde la tarjeta de "
            f"la tarea #{entrenamiento.id_r} ('Traer el modelo entrenado a tu PC'; está "
            "entre las terminadas) y reintentá esta, o corré la inferencia en el cluster."
        )

    # ── Cargar corpus limpio ─────────────────────────────────────────────────
    rows = crud.mensajes_limpios_para_run(session, run).all()
    if not rows:
        session.close()
        log.warning("modelo_sin_corpus",
                    detalle="No hay textos limpios para este run/pipeline/scope.")
        return
    ids      = [r.id_m for r in rows]
    ids_hilo = [r.id_t for r in rows]
    texts    = [r.clean_message_mv for r in rows]

    log.info("corpus_cargado", documentos=len(texts), unidad=config.unidad, nombre_mdl=name_mdl)

    # Cierra la transacción de lectura y devuelve la conexión al pool antes de
    # correr el modelo (que puede tardar horas o días). Al volver para guardar,
    # la sesión toma del pool una conexión verificada por `pool_pre_ping`.
    session.close()

    # ── Entrenar / cargar e inferir ──────────────────────────────────────────
    resultado = ejecutar_modelo(
        clase, hiperparams, texts, ids,
        ids_hilo=ids_hilo,
        entrenar=is_training, ruta_artefacto=ruta, config=config,
        directorio_embeddings=MODELOS_DIR / "embeddings", compartir_embeddings=True, log=log,
    )
    asig = resultado.asignaciones

    # ── Persistencia ─────────────────────────────────────────────────────────
    # Siempre bajo el id_r actual (sea entrenamiento o inferencia), para que los
    # runs no pisen sus históricos en message_dt. Es la misma función que usa el
    # importador de resultados del cluster.
    if not config.derivar_hilos:
        log.info("hilos_omitidos", detalle="derivar_hilos es falso: no se calcula thread_dt.")
    guardados = crud.guardar_resultado_modelo(
        session, id_r, resultado.topicos,
        list(zip(asig.ids.tolist(), asig.topic_idx.tolist(), asig.scores.tolist())),
        derivar_hilos=config.derivar_hilos,
    )
    session.commit()

    log.info("resultados_guardados", **guardados, secs=log.segundos)


def ejecutar(run, log: JobLog, session) -> None:
    """Despacha según el tipo de run (implícito por `id_mi`, ver README).

    El preprocesamiento siempre corre. Si el run tiene modelo asociado
    (`id_mi IS NOT NULL`), se ejecuta también la fase de modelado.
    """
    tiene_modelo = run.id_mi is not None
    _ejecutar_preprocesamiento(run, log, session)

    if tiene_modelo:
        _ejecutar_modelo(run, log, session)


def _load_evaluation_input(run, requires: frozenset[str], session) -> EvaluationInput:
    """Arma la entrada del método con `crud`, cargando sólo lo que pidió."""
    data = EvaluationInput(id_r=run.id_r)
    if "topics" in requires:
        data.topics = {
            t.id_dt: build_topic(t.name_dt, t.keywords_dt, t.is_outlier_dt)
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
        # Los embeddings no están en la base: quedan en `.npy` por modelo y textos
        # (`MODELOS_DIR/embeddings/`, ver lib/nlp_processor). Cargarlos para
        # evaluar todavía no está hecho.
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
        session.close()
        log.info("input_loaded",
                 **{campo: len(getattr(data, campo)) for campo in sorted(requires)},
                 secs=log.segundos)
        results = evaluate(key, data)
    except Exception as e:
        error = f"{type(e).__name__}: {e}"
        log.error("fail", error=error, secs=log.segundos)
        session.rollback()
        crud.close_evaluation(session, id_r, id_em, ERROR, error_result(key, error))
        session.commit()
        log.info("end", status=ERROR, secs=log.segundos)
        return

    crud.close_evaluation(session, id_r, id_em, FINISHED, results)
    session.commit()
    log.info("end", status=FINISHED, resultado=results["global"], secs=log.segundos)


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

        # El id se lee antes de correr: `ejecutar` cierra la sesión mientras corre
        # el modelo, y después el objeto `run` queda desconectado.
        id_r = run.id_r
        # Nombres y no ids: el log lo lee una persona desde el frontend.
        log = JobLog(
            "processing",
            nombre_corrida_run(id_r),
            job=f"run:{id_r}",
            pipeline=run.preprocessing_pipeline_1.name_pp if run.preprocessing_pipeline_1 else None,
        )
        nombre_instancia = (
            f"{run.model_instance_1.name_mi} ({run.model_instance_1.model_1.name_mdl})"
            if run.model_instance_1 else "sin modelo"
        )
        corrida = run.desc_r or f"Tarea {id_r}"
        corpus = run.snapshot_1.name_ss if run.snapshot_1 else "corpus completo"

        crud.iniciar_run(session, id_r)
        session.commit()
        log.info("start", corrida=corrida, modelo=nombre_instancia, corpus=corpus)

        try:
            ejecutar(run, log, session)
        except Exception as e:
            log.error("fail", error=f"{type(e).__name__}: {e}", secs=log.segundos)
            session.rollback()
            crud.cerrar_run(session, id_r, ERROR)
            session.commit()
            log.info("end", status=ERROR, secs=log.segundos)
            return

        crud.cerrar_run(session, id_r, FINISHED)
        session.commit()
        log.info("end", status=FINISHED, secs=log.segundos)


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