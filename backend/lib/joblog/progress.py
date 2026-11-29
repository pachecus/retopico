"""Progreso de un run a partir de su log: en qué fase está, cuánto lleva y
cuánto le falta.

Función pura sobre las líneas ya parseadas (`leer_log`), sin base ni
archivos, para poder probarla contra logs guardados. Lo único que sabe del
orquestador y de los modelos son los nombres de sus eventos: si un modelo
suma un evento nuevo, alcanza con agregarlo a las tablas de acá.

Sólo se estima el tiempo de las fases que loguean "hecho de total" (el
preprocesamiento, las iteraciones de GSDMM, las épocas del ETM). Las que son
una caja negra (el Gibbs de BTM, la consolidación del LLM) muestran la fase y
cuánto lleva, sin inventar un restante.
"""

from datetime import datetime

# Evento -> fase que está corriendo DESPUÉS de esa línea. Un evento que no
# está acá (un warning, por ejemplo) no cambia la fase.
_PHASE_AFTER = {
    "start": "Preprocesamiento",
    "preprocessing_start": "Preprocesamiento",
    "progreso": "Preprocesamiento",
    "preprocesamiento_completo": "Cargando corpus",
    "corpus_cargado": "Preparando el modelo",
    "entrenamiento_inicio": "Preparando el modelo",
    "modelo_cargando": "Cargando el modelo",
    # BTM
    "btm_init": "BTM: vocabulario",
    "btm_extracting_vocab": "BTM: vocabulario",
    "btm_vocab_ready": "BTM: biterms",
    "btm_biterms_ready": "BTM: muestreo de Gibbs",
    "btm_gibbs_start": "BTM: muestreo de Gibbs",
    "btm_fit_done": "Inferencia",
    "btm_model_saved": "Inferencia",
    "btm_model_loaded": "Inferencia",
    # BDP
    "bdp_init": "BDP: vocabulario",
    "bdp_extracting_vocab": "BDP: vocabulario",
    "bdp_vocab_ready": "BDP: biterms",
    "bdp_biterms_ready": "BDP: muestreo de Gibbs",
    "bdp_gibbs_start": "BDP: muestreo de Gibbs",
    "bdp_fit_done": "Inferencia",
    "bdp_model_saved": "Inferencia",
    "bdp_model_loaded": "Inferencia",
    # LDA
    "lda_init": "LDA: vocabulario",
    "lda_extracting_vocab": "LDA: vocabulario",
    "lda_vocab_ready": "LDA: entrenamiento",
    "lda_fit_start": "LDA: entrenamiento",
    "lda_fit_done": "Inferencia",
    "lda_model_saved": "Inferencia",
    "lda_model_loaded": "Inferencia",
    # GSDMM
    "gsdmm_init": "GSDMM: vocabulario",
    "gsdmm_vocabulario_listo": "GSDMM: muestreo de Gibbs",
    "gsdmm_iteracion": "GSDMM: muestreo de Gibbs",
    "gsdmm_scores_inicio": "GSDMM: scores",
    "gsdmm_fit_completo": "Inferencia",
    "gsdmm_modelo_guardado": "Inferencia",
    "gsdmm_modelo_cargado": "Inferencia",
    # ETM
    "etm_fit_inicio": "ETM: vocabulario",
    "etm_vectores_inicio": "ETM: vectores pre-entrenados",
    "etm_vectores_listos": "ETM: vocabulario",
    "etm_vocabulario_listo": "ETM: entrenamiento",
    "etm_skipgram_inicio": "ETM: skip-gram",
    "etm_skipgram_listo": "ETM: entrenamiento",
    "etm_entrenamiento_inicio": "ETM: entrenamiento",
    "etm_epoca": "ETM: entrenamiento",
    "etm_fit_completo": "Inferencia",
    "etm_modelo_guardado": "Inferencia",
    "etm_modelo_cargado": "Inferencia",
    # LLM (TopicGPT)
    "llm_init": "LLM: descubrimiento de tópicos",
    "llm_discovery_start": "LLM: descubrimiento de tópicos",
    "llm_discovery_progress": "LLM: descubrimiento de tópicos",
    "llm_candidates_ready": "LLM: consolidación",
    "llm_fit_done": "Inferencia",
    "llm_model_saved": "Inferencia",
    "llm_model_loaded": "Inferencia",
    "llm_assign_progress": "LLM: asignación de mensajes",
    # Común a los modelos
    "modelo_guardado": "Inferencia",
    "btm_transform_done": "Guardando resultados",
    "bdp_transform_done": "Guardando resultados",
    "lda_transform_done": "Guardando resultados",
    "gsdmm_transform_completo": "Guardando resultados",
    "etm_transform_completo": "Guardando resultados",
    "llm_transform_done": "Guardando resultados",
    "inferencia_completa": "Guardando resultados",
    "resultados_guardados": "Cerrando",
}

# Eventos que dicen "hecho de total": evento -> (campo hecho, campo total).
# El total del preprocesamiento no viene en la línea sino en
# `preprocessing_start` (ver `_TOTAL_FROM`).
_MEASURABLE = {
    "progreso": ("procesados", None),
    "gsdmm_iteracion": ("iteracion", "iteraciones"),
    "etm_epoca": ("epoca", "epocas"),
    "llm_discovery_progress": ("batch", "total_batches"),
    "llm_assign_progress": ("batch", "total_batches"),
}
_TOTAL_FROM = {"progreso": ("preprocessing_start", "pending")}

# Cuántos avances recientes se usan para medir el ritmo (ver el final de
# `summarize_progress`).
_RATE_WINDOW = 20

_UNITS = {
    "progreso": "mensajes",
    "gsdmm_iteracion": "iteraciones",
    "etm_epoca": "épocas",
    "llm_discovery_progress": "lotes",
    "llm_assign_progress": "lotes",
}


def _ts(line: dict) -> datetime | None:
    try:
        return datetime.fromisoformat(line["ts"])
    except (KeyError, TypeError, ValueError):
        return None


def summarize_progress(lines: list[dict], now: datetime | None = None) -> dict:
    """Resume el log de un run.

    Devuelve:
      - `phase`: fase actual (texto para mostrar), o None si el log está vacío.
      - `finished`: True si ya hay un `end`; `status` trae su estado.
      - `done` / `total` / `unit` / `fraction`: avance de la fase, si es
        medible. `total` y `fraction` quedan en None si no se conoce el total
        (logs viejos de preprocesamiento, sin `preprocessing_start`).
      - `phase_elapsed_secs`: cuánto lleva la fase actual.
      - `eta_secs`: cuánto le falta a la fase actual al ritmo de sus últimos
        avances, descontado lo que pasó desde la última línea. None si no
        es medible o todavía no hay ritmo.
      - `elapsed_secs`: cuánto lleva el run entero.

    `now` es para poder probarla con logs viejos; por defecto, ahora.
    """
    now = now or datetime.now()
    result = {
        "phase": None, "finished": False, "status": None,
        "done": None, "total": None, "unit": None, "fraction": None,
        "phase_elapsed_secs": None, "eta_secs": None, "elapsed_secs": None,
    }
    dated = [(line, _ts(line)) for line in lines if _ts(line) is not None]
    if not dated:
        return result

    first_ts = dated[0][1]
    last_line, last_ts = dated[-1]

    if last_line.get("event") == "end":
        result.update(
            phase="Terminado", finished=True, status=last_line.get("status"),
            elapsed_secs=(last_ts - first_ts).total_seconds(),
        )
        return result

    # Fase de cada línea, arrastrando la anterior en los eventos que no la
    # cambian. Dónde empezó la fase actual depende de qué la abrió: un avance
    # (`progreso`, `etm_epoca`...) se loguea con ese trabajo ya hecho, así que
    # arrancó cuando terminó la línea previa; un evento de paso (`corpus_cargado`,
    # `btm_gibbs_start`...) se loguea justo antes de empezarla, y es su inicio.
    phase = None
    phase_start = first_ts
    previous_ts = first_ts
    totals: dict[str, int] = {}
    for line, ts in dated:
        event = line.get("event")
        if event == "preprocessing_start" and line.get("pending") is not None:
            totals["preprocessing_start"] = line["pending"]
        new_phase = _PHASE_AFTER.get(event, phase)
        if new_phase != phase:
            phase = new_phase
            phase_start = previous_ts if event in _MEASURABLE else ts
        previous_ts = ts

    result["phase"] = phase
    result["phase_elapsed_secs"] = (now - phase_start).total_seconds()
    result["elapsed_secs"] = (now - first_ts).total_seconds()

    # Avance: las últimas líneas medibles de la fase actual, de la más nueva
    # a la más vieja.
    recent = []
    for line, ts in reversed(dated):
        event = line.get("event")
        if event not in _MEASURABLE:
            continue
        if _PHASE_AFTER.get(event) != phase or len(recent) == _RATE_WINDOW:
            break
        done_field, _ = _MEASURABLE[event]
        if line.get(done_field) is not None:
            recent.append((line, ts))
    if not recent:
        return result

    line, ts = recent[0]
    event = line["event"]
    done_field, total_field = _MEASURABLE[event]
    done = line[done_field]
    if total_field is not None:
        total = line.get(total_field)
    else:
        source, _ = _TOTAL_FROM[event]
        total = totals.get(source)
    result.update(done=done, total=total, unit=_UNITS[event])
    if not total:
        return result
    result["fraction"] = min(done / total, 1.0)

    # Ritmo sobre la ventana de avances y no desde el inicio de la fase: el
    # primer lote arrastra el arranque (cargar Gemma son minutos) y el ritmo
    # cambia a lo largo de la corrida (los lotes con reintentos tardan más).
    # Con un solo avance no hay ventana, y se mide desde el inicio de la fase.
    oldest_line, oldest_ts = recent[-1]
    if len(recent) > 1:
        advanced = done - oldest_line[done_field]
        spent = (ts - oldest_ts).total_seconds()
    else:
        advanced = done
        spent = (ts - phase_start).total_seconds()
    if advanced > 0 and spent > 0:
        remaining = (total - done) * spent / advanced - (now - ts).total_seconds()
        result["eta_secs"] = max(remaining, 0.0)

    return result
