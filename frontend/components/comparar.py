"""
Componente: comparar runs entre sí, propios e importados.

Un run propio llega de `/runs` y su ficha (`/runs/{id_r}/exportar/ficha`); uno
importado, de `/runs-importados` y su `ficha_ir`. Acá se llevan los dos a una
misma forma (`own_run`, `imported_run`) y sobre ella se calcula lo que la página
de comparación necesita: los hiperparámetros que cambian, qué hace que dos runs
no sean comparables y cuál es el mejor en cada métrica. Funciones puras, sin
Streamlit ni API, igual que `calidad_topicos.py`: sólo leen, no modifican ningún
run.

Un run propio sin ninguna evaluación terminada no tiene ficha (la API la
rechaza). Entra igual, con lo que trae el listado: sin resultados, con el
snapshot y el pipeline sólo por nombre.
"""

import json
import math

from .estados import FINISHED, READY, RUNNING
from .calidad_topicos import ALERTS, SIMILARITY_OVERLAP, topic_rows

OWN = "propio"
IMPORTED = "importado"

# Igual a `grilla.CLAVE_GRILLA`. No se importa de ahí porque `grilla.py` trae
# Streamlit (vía `cluster.py`) y este módulo no lo usa.
GRID_KEY = "grilla"

# Las claves de `params_r` que arman el corpus de un run: son las que lee
# `crud.mensajes_para_run`. Si ahí se agrega un filtro, va también acá. Las
# demás (`grilla`, `cluster`) son operativas y no hacen distinto el corpus.
# `foros` también lo arma, pero se compara aparte por nombre (`sources`): los
# `id_f` de un run importado son los de otra base.
CORPUS_KEYS = ("fecha_inicio", "fecha_fin", "idiomas", "prob_min", "prob_max")

# De la configuración de ejecución que `params_mi` mezcla con los
# hiperparámetros (ver `separar_config` en `lib/nlp_processor/ejecucion.py`),
# las que no cambian qué tópicos salen. `unidad` y `embeddings` sí lo cambian y
# se comparan como un hiperparámetro más.
HIDDEN_PARAMS = ("hilos", "dispositivo", "precision", "derivar_hilos", "trust_remote_code")

# Los métodos que usan los pesos de las palabras: P(w|z) en BTM y en el ETM,
# c-TF-IDF en BERTopic. Entre modelos distintos sus números no se comparan.
WEIGHTED_METHODS = ("topic_similarity", "coherence_npmi_weighted")

# Hacia dónde es mejor el valor global de cada método: "high", "low" o None
# si no tiene un lado bueno. Mismo criterio que `METHOD_HINTS`.
BETTER = {
    "topic_diversity": "high",
    "coherence_npmi": "high",
    "coherence_cv": "high",
    "assignment_coverage": "high",
    "topic_similarity": "low",
    "coherence_npmi_weighted": "high",
}

# El campo del resultado global con el que se compara cada método. Es `value`,
# salvo en la cobertura: su `value` es la concentración sin ajustar, que crece
# cuanto más chicos son los tópicos y no se compara entre runs.
GLOBAL_FIELD = {"assignment_coverage": "lift_normalized"}

# El valor global que daría el azar, donde lo hay: la línea de referencia de
# los gráficos.
RANDOM = {
    "coherence_npmi": 0.0,
    "coherence_npmi_weighted": 0.0,
    "assignment_coverage": 0.0,
}

# Dónde otra página deja lo que Comparar runs tiene que abrir ya elegido. No
# es la clave de un widget: Streamlit borra el estado de los widgets que no se
# dibujaron en la página anterior, y la página lo copia a los suyos al arrancar.
PRESELECT = "cmp_preselect"


def preselection(grids: list[str] | None = None, runs: list[tuple] | None = None) -> dict:
    """Lo que se guarda en `st.session_state[PRESELECT]` antes de
    `st.switch_page("pages/Comparar.py")`: grillas, runs sueltos o las dos
    cosas. Los runs son claves `(OWN, id_r)` o `(IMPORTED, id_ir)`."""
    return {"grids": list(grids or []), "runs": list(runs or [])}

# Los niveles de un aviso: `warning` puede invalidar la comparación, `info`
# sólo conviene saberlo.
WARNING, INFO = "warning", "info"


def _signature(value) -> str:
    """Un valor cualquiera como texto estable, para agrupar por igualdad."""
    return json.dumps(value, sort_keys=True, ensure_ascii=False, default=str)


def _finished(evaluations: list[dict] | None) -> dict[str, dict]:
    """`{name_em: results_ev}` de las evaluaciones de una ficha. La ficha ya
    trae sólo las terminadas y sin error."""
    return {ev["name_em"]: ev["results_ev"] for ev in evaluations or []}


def hyperparams(params_mi: dict | None, params_mdl: dict | None = None) -> dict:
    """Los hiperparámetros de una instancia, con los que se dejaron en su
    valor por defecto completados desde el schema del modelo y sin la
    configuración que no cambia el resultado (`HIDDEN_PARAMS`).

    Completar los defaults hace que una instancia que no escribió `alpha` y otra
    que escribió el mismo valor que el default no aparezcan como distintas.
    """
    props = (params_mdl or {}).get("properties") or {}
    values = {key: prop["default"] for key, prop in props.items() if "default" in prop}
    values.update(params_mi or {})
    embeddings = values.get("embeddings")
    # `"modelo-x"` y `{"modelo": "modelo-x"}` son lo mismo para `separar_config`.
    if isinstance(embeddings, dict) and set(embeddings) == {"modelo"}:
        values["embeddings"] = embeddings["modelo"]
    return {key: value for key, value in values.items() if key not in HIDDEN_PARAMS}


def _corpus_filters(params_r: dict | None) -> dict:
    filters = {key: (params_r or {}).get(key) for key in CORPUS_KEYS}
    if filters["idiomas"]:
        filters["idiomas"] = sorted(filters["idiomas"])
    return {key: value for key, value in filters.items() if value not in (None, [])}


def _normal_sources(sources: list[dict] | None) -> list[dict] | None:
    """Las fuentes con la forma del `sources` de la ficha, o None si entran
    todos los foros. Una lista que incluye todos los foros de cada red es lo
    mismo que no filtrar, y se lleva a None para que no parezca otro corpus."""
    if sources is None:
        return None
    if all(len(red["forums"]) == red["total"] for red in sources):
        return None
    return sorted(
        ({"name_sm": red["name_sm"], "forums": sorted(red["forums"]), "total": red["total"]}
         for red in sources),
        key=lambda red: str(red["name_sm"]),
    )


def _corpus(setup: dict | None, params_r: dict | None, snapshot_name: str | None,
            pipeline_name: str | None, sources: list[dict] | None) -> dict:
    """El corpus de un run, de su ficha (`setup`, la parte con `run`,
    `snapshot`, `pipeline` y `sources`) o, sin ficha, de lo que trae el
    listado."""
    if setup:
        snapshot = setup.get("snapshot")
        pipeline = setup["pipeline"]
        return {
            "snapshot": snapshot and {"name": snapshot["name_ss"], "messages": snapshot.get("msg_qtty_ss")},
            "filters": _corpus_filters(setup["run"].get("params_r")),
            "sources": _normal_sources(setup.get("sources")),
            "pipeline": {
                "name": pipeline["name_pp"],
                "steps": [[s["name_p"], s["version_p"], s["params_p"]] for s in pipeline["steps"]],
            },
        }
    return {
        "snapshot": snapshot_name and {"name": snapshot_name, "messages": None},
        "filters": _corpus_filters(params_r),
        "sources": _normal_sources(sources),
        "pipeline": {"name": pipeline_name, "steps": None},
    }


def own_run(run: dict, ficha: dict | None = None, evaluations: list[dict] | None = None,
            instance: dict | None = None, sources: list[dict] | None = None) -> dict:
    """Un run propio en la forma común.

    - `run`: la fila de `/runs`.
    - `ficha`: la de `/runs/{id_r}/exportar/ficha`, o None si el run no tiene
      ninguna evaluación terminada.
    - `evaluations`: las filas de `/evaluations` (de todos los runs: se filtran
      acá), para saber el estado de cada método aunque no haya terminado.
    - `instance`: la fila de `/model-instances` de su instancia. Sólo hace
      falta sin ficha, para los hiperparámetros.
    - `sources`: lo que arma `fuentes.fuentes_de_params` con su `params_r`.
      Sólo hace falta sin ficha.
    """
    status = {ev["name_em"]: ev["status_ev"] for ev in evaluations or []
              if ev["id_r"] == run["id_r"]}
    if ficha:
        model, mi = ficha["model"], ficha["model_instance"]
        params = hyperparams(mi.get("params_mi"), model.get("params_mdl"))
        model_name, instance_name = model["name_mdl"], mi["name_mi"]
    else:
        params = hyperparams((instance or {}).get("params_mi"), (instance or {}).get("params_mdl"))
        model_name, instance_name = run.get("modelo"), run.get("instancia")
    return {
        "key": (OWN, run["id_r"]),
        "label": f"#{run['id_r']} · {model_name or '—'} · {instance_name or run.get('desc_r') or '—'}",
        "short": f"#{run['id_r']}",
        "imported": False,
        "evaluable": run.get("id_mi") is not None and run.get("status_r") == FINISHED,
        "has_ficha": bool(ficha),
        "model": model_name,
        "instance": instance_name,
        "is_training": run.get("is_training_r"),
        "date": run.get("date_r"),
        "grid": (run.get("params_r") or {}).get(GRID_KEY),
        "hyperparams": params,
        "corpus": _corpus(ficha, run.get("params_r"), run.get("snapshot"),
                          run.get("pipeline"), sources),
        "results": _finished(ficha and ficha.get("evaluations")),
        "status": status,
        "topics": (ficha or {}).get("topics"),
    }


def imported_run(row: dict) -> dict:
    """Un run importado en la forma común. `row` es lo que devuelve
    `/runs-importados/{id_ir}`: la fila del listado con su `ficha_ir`.

    No se puede evaluar acá: sus mensajes están en la base de quien lo
    exportó."""
    ficha = row["ficha_ir"]
    model, mi = ficha["model"], ficha["model_instance"]
    results = _finished(ficha.get("evaluations"))
    return {
        "key": (IMPORTED, row["id_ir"]),
        "label": (f"importado · {row['author_ir']} · #{row['origin_id_r_ir']} · "
                  f"{model['name_mdl'] or '—'} · {mi['name_mi'] or row.get('desc_ir') or '—'}"),
        "short": f"imp. {row['author_ir']} #{row['origin_id_r_ir']}",
        "imported": True,
        "evaluable": False,
        "has_ficha": True,
        "model": model["name_mdl"],
        "instance": mi["name_mi"],
        "is_training": ficha["run"].get("is_training_r"),
        "date": ficha["run"].get("date_r"),
        "grid": (ficha["run"].get("params_r") or {}).get(GRID_KEY),
        "hyperparams": hyperparams(mi.get("params_mi"), model.get("params_mdl")),
        "corpus": _corpus(ficha, None, None, None, None),
        "results": results,
        "status": dict.fromkeys(results, FINISHED),
        "topics": ficha.get("topics"),
    }


# ── Hiperparámetros ───────────────────────────────────────────────────────────
def varying_hyperparams(runs: list[dict]) -> tuple[list[str], dict]:
    """`(cambian, fijos)`: las claves cuyo valor no es el mismo en todos los
    runs, en el orden en que aparecen, y `{clave: valor}` de las que valen
    igual en todos.

    Una clave que un run no tiene (otro modelo) cuenta como un valor distinto:
    `num_topics` de BTM no está en BERTopic, así que con los dos es de las que
    cambian y la columna queda vacía en los de BERTopic.
    """
    keys = list(dict.fromkeys(key for run in runs for key in run["hyperparams"]))
    varying, fixed = [], {}
    for key in keys:
        values = {_signature(run["hyperparams"].get(key, "<sin clave>")) for run in runs}
        if len(values) > 1:
            varying.append(key)
        else:
            fixed[key] = runs[0]["hyperparams"][key]
    return varying, fixed


def varying_by_model(runs: list[dict]) -> dict[str, list[str]]:
    """`{modelo: claves que cambian entre los runs de ese modelo}`.

    Con modelos distintos casi ninguna clave se comparte (`num_topics` de BTM,
    `min_cluster_size` de BERTopic) y `varying_hyperparams` sobre todos junta
    decenas. Por modelo quedan las que de verdad distinguen a un run de sus
    pares. Un modelo con un solo run elegido no tiene ninguna.
    """
    by_model: dict[str, list[dict]] = {}
    for run in runs:
        by_model.setdefault(run["model"], []).append(run)
    return {model: varying_hyperparams(group)[0] for model, group in by_model.items()}


# ── Métricas ──────────────────────────────────────────────────────────────────
def global_value(run: dict, name_em: str) -> float | None:
    """El valor global de un método en un run (ver `GLOBAL_FIELD`), o None si no
    lo tiene. Un resultado anterior a la versión 3 no trae `lift_normalized`: queda
    vacío y no cae a la concentración sin ajustar, que está en otra escala."""
    summary = (run["results"].get(name_em) or {}).get("global") or {}
    return summary.get(GLOBAL_FIELD.get(name_em, "value"))


def assignment_use(run: dict) -> dict | None:
    """`{"use", "outliers"}` de un run, como fracciones de todos sus mensajes con
    texto, o None sin `assignment_coverage`. Su `zero_coverage` no cuenta a los
    outliers: mandar mensajes difíciles ahí lo mejora, y al compararlo sobre el
    total no. Es el «con outliers» de la tarjeta de Tópicos.

    `messages_outlier` está en el global desde la versión 4 y en `detail` en la 3."""
    result = run["results"].get("assignment_coverage") or {}
    summary = result.get("global") or {}
    messages, zero = summary.get("messages"), summary.get("zero_coverage")
    if messages is None or zero is None:
        return None
    outliers = summary.get("messages_outlier")
    if outliers is None:
        outliers = (result.get("detail") or {}).get("messages_outlier") or 0
    total = messages + outliers
    if not total:
        return None
    return {"use": (1 - zero) * messages / total, "outliers": outliers / total}


def topic_count(run: dict) -> int | None:
    """Cuántos tópicos sacó el run, sin el grupo sin tópico. Sale de
    `topic_diversity`, como en el Dashboard; si no está, de los tópicos de la
    ficha."""
    diversity = (run["results"].get("topic_diversity") or {}).get("global") or {}
    if diversity.get("topics") is not None:
        return diversity["topics"]
    if run["topics"] is None:
        return None
    return sum(1 for topic in run["topics"] if not topic.get("is_outlier_dt"))


def best_runs(runs: list[dict], name_em: str) -> list[tuple]:
    """Las claves de los runs con el mejor valor de un método (más de una si
    empatan). Vacía si el método no tiene un lado bueno o si lo tienen menos
    de dos runs: con uno solo no hay nada que comparar."""
    better = BETTER.get(name_em)
    values = [(global_value(run, name_em), run["key"]) for run in runs]
    values = [(value, key) for value, key in values if value is not None]
    if better is None or len(values) < 2:
        return []
    best = (max if better == "high" else min)(value for value, _ in values)
    return [key for value, key in values if value == best]


def pareto_front(runs: list[dict], x_name: str, y_name: str) -> list[tuple]:
    """Las claves de los runs que ningún otro supera en las dos métricas a la
    vez, ordenadas por la primera: el frente de Pareto.

    Un run domina a otro si es al menos igual de bueno en las dos y mejor en
    una, según `BETTER`. Una métrica sin lado bueno no tiene frente: vacía.
    Los runs sin alguno de los dos valores quedan afuera.
    """
    bx, by = BETTER.get(x_name), BETTER.get(y_name)
    if bx is None or by is None:
        return []
    # Todo a "más es mejor": así dominar es comparar con >=.
    sx, sy = (1 if bx == "high" else -1), (1 if by == "high" else -1)
    points = [(run["key"], global_value(run, x_name), global_value(run, y_name)) for run in runs]
    points = [(key, x, y) for key, x, y in points if x is not None and y is not None]

    def dominated(x, y):
        return any(sx * ox >= sx * x and sy * oy >= sy * y and (ox, oy) != (x, y)
                   for _, ox, oy in points)

    front = [(key, x) for key, x, y in points if not dominated(x, y)]
    return [key for key, _ in sorted(front, key=lambda p: p[1])]


def _is_number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def hyperparam_points(runs: list[dict], x_key: str, color_key: str | None,
                      methods: list[str]) -> tuple[list[dict], bool]:
    """`(puntos, x_numérico)` para graficar las métricas contra un
    hiperparámetro: un punto por run que tiene la clave, con `x`, `color` (el
    valor de `color_key` como texto, o None) y el valor global de cada método.

    El eje es numérico si todos los valores lo son (`null` no cuenta: un
    `alpha=null` es "automático", no un número). Si no, va por categorías, con
    los valores como texto.
    """
    with_key = [run for run in runs if x_key in run["hyperparams"]]
    numeric = bool(with_key) and all(_is_number(run["hyperparams"][x_key]) for run in with_key)
    points = []
    for run in with_key:
        x = run["hyperparams"][x_key]
        points.append({
            "key": run["key"],
            "short": run["short"],
            "label": run["label"],
            "model": run["model"],
            "imported": run["imported"],
            "x": x if numeric else value_text(x),
            "color": value_text(run["hyperparams"].get(color_key)) if color_key else None,
            **{name: global_value(run, name) for name in methods},
        })
    return points, numeric


# ── Por tópico ────────────────────────────────────────────────────────────────
# Método → la clave de `topic_rows` con su valor en cada tópico.
PER_TOPIC = {
    "coherence_npmi": "npmi",
    "coherence_npmi_weighted": "npmi_weighted",
    "coherence_cv": "cv",
    "assignment_coverage": "lift_normalized",
    "topic_similarity": "similarity",
    "topic_diversity": "exclusive_words",
}
# El azar por tópico, para la línea de referencia: el mismo que el global.
RANDOM_PER_TOPIC = {"npmi": 0.0, "npmi_weighted": 0.0, "lift_normalized": 0.0}


def run_topics(run: dict) -> list[dict]:
    """Las filas de `calidad_topicos.topic_rows` de un run, con el grupo sin
    tópico incluido (`is_outlier`): son las mismas que muestra Tópicos."""
    return topic_rows(run["results"], run["topics"])


def _alert_possible(results: dict, alert: str) -> bool:
    """Si el run tiene las evaluaciones que hacen falta para que la alerta se
    dispare. Sin ellas no es que no la tenga: no se puede saber. El criterio de
    cada una está en `calidad_topicos.topic_alerts`."""
    has = results.__contains__
    return {
        "random": has("assignment_coverage"),
        "catchall": has("assignment_coverage") and has("topic_diversity"),
        "incoherent": has("coherence_npmi"),
        "similar": has("topic_similarity"),
        "template": has("assignment_coverage"),
        # Las palabras evaluadas salen de una coherencia o de la diversidad.
        "few_words": any(map(has, ("coherence_npmi", "coherence_cv",
                                   "coherence_npmi_weighted", "topic_diversity"))),
        "marginal": has("source_flow") or has("assignment_coverage"),
    }[alert]


def alert_counts(run: dict) -> dict:
    """`{"topics": K, alerta: tópicos con ella o None, "any": tópicos con
    alguna}` de un run, sin el grupo sin tópico. None es que el run no tiene la
    evaluación que esa alerta necesita."""
    rows = [row for row in run_topics(run) if not row["is_outlier"]]
    counts = {"topics": len(rows)}
    for alert in ALERTS:
        counts[alert] = (sum(1 for row in rows if alert in row["alerts"])
                         if _alert_possible(run["results"], alert) else None)
    counts["any"] = sum(1 for row in rows if row["alerts"])
    return counts


def topic_sizes(run: dict) -> tuple[list[dict], float | None]:
    """`(tópicos, sin_tópico)`: las filas con `share` (el % de los mensajes del
    run) de mayor a menor, sin el grupo sin tópico, y el % de ese grupo (None
    si el run no lo tiene)."""
    rows = [row for row in run_topics(run) if row["share"] is not None]
    outlier = next((row["share"] for row in rows if row["is_outlier"]), None)
    topics = sorted((row for row in rows if not row["is_outlier"]), key=lambda r: -r["share"])
    return topics, outlier


# ── Posiciones ────────────────────────────────────────────────────────────────
def ranks(runs: list[dict], methods: list[str]) -> dict[tuple, dict[str, int]]:
    """`{clave: {name_em: puesto}}`: en qué puesto queda cada run en cada
    método, el 1 el mejor según `BETTER`. Los empates comparten puesto y el
    siguiente salta (1, 1, 3). Un método sin lado bueno no entra; un run sin
    valor en un método no tiene puesto en él."""
    table: dict[tuple, dict[str, int]] = {run["key"]: {} for run in runs}
    for name in methods:
        better = BETTER.get(name)
        if better is None:
            continue
        values = [(global_value(run, name), run["key"]) for run in runs]
        values = [(v, k) for v, k in values if v is not None]
        sign = -1 if better == "high" else 1
        for key in table:
            mine = next((v for v, k in values if k == key), None)
            if mine is not None:
                table[key][name] = 1 + sum(1 for v, _ in values if sign * v < sign * mine)
    return table


# ── Parejas de tópicos entre dos runs ─────────────────────────────────────────
# Desde qué similitud dos tópicos de runs distintos cuentan como pareja: el
# mismo umbral que la alerta "Parecido a otro" dentro de un run.
PAIR_THRESHOLD = SIMILARITY_OVERLAP


def topic_weights(topic: dict, top_n: int = 10) -> dict[str, float]:
    """`{palabra: peso}` de las top-N de un tópico de la ficha, en minúsculas,
    sueltas y sin repetir, como `Topic.top_weights` en `lib/evaluation`: cada
    parte de una frase lleva el peso de la frase.

    Las palabras salen del nombre sólo en los guardados antes de `keywords_dt`
    (NULL), y pesan 1. Un `keywords_dt` vacío es un tópico sin palabras. Si
    ninguna palabra tiene peso, todas pesan 1."""
    keywords = topic.get("keywords_dt")
    if keywords is None:
        pairs = [[word] for word in (topic.get("name_dt") or "").split(", ") if word]
    else:
        pairs = [pair for pair in keywords if pair]
    top: dict[str, float] = {}
    for pair in pairs:
        weight = float(pair[1] or 0) if len(pair) > 1 else 0.0
        for part in str(pair[0]).lower().split():
            top.setdefault(part, weight)
    top = dict(list(top.items())[:top_n])
    if any(w > 0 for w in top.values()):
        return top
    return dict.fromkeys(top, 1.0)


def _cosine(a: dict, b: dict) -> float:
    dot = sum(a[w] * b[w] for w in a if w in b)
    na, nb = math.sqrt(sum(v * v for v in a.values())), math.sqrt(sum(v * v for v in b.values()))
    return dot / (na * nb) if na and nb else 0.0


def _dense_cosine(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    na, nb = math.sqrt(sum(x * x for x in a)), math.sqrt(sum(y * y for y in b))
    return dot / (na * nb) if na and nb else 0.0


def topic_matching(run_a: dict, run_b: dict, embedding: str | None = None) -> dict:
    """Cómo se corresponden los tópicos de dos runs.

    La similitud entre un tópico de A y uno de B es el coseno de los pesos de
    sus top 10 palabras (el criterio de `topic_similarity`, entre runs), o el de
    sus vectores centrados si se pasa `embedding`, una variante
    `topic_embedding_*` que tienen los dos runs. El grupo sin tópico no entra.

    Devuelve `{"a", "b", "matrix", "pairs_a", "pairs_b", "mutual"}`: los
    tópicos de A (filas de `topic_rows`) de mayor a menor, los de B ordenados
    para que cada pareja quede cerca de la diagonal, la matriz A×B, para cada
    tópico su mejor pareja del otro lado (`{"topic", "match", "value",
    "shared"}`), y las parejas de A que además son la mejor de su tópico de B.
    """
    def topics_of(run):
        rows = [r for r in run_topics(run) if not r["is_outlier"]]
        # Sin `source_flow` no hay tamaño: el orden queda el de los tópicos.
        rows.sort(key=lambda r: -(r["share"] or 0))
        by_id = {str(t["id_dt"]): t for t in run["topics"] or []}
        return rows, by_id

    rows_a, by_id_a = topics_of(run_a)
    rows_b, by_id_b = topics_of(run_b)
    if embedding:
        vec_a = {k: v["vector"] for k, v in run_a["results"][embedding]["per_topic"].items()}
        vec_b = {k: v["vector"] for k, v in run_b["results"][embedding]["per_topic"].items()}
        rows_a = [r for r in rows_a if r["id_dt"] in vec_a]
        rows_b = [r for r in rows_b if r["id_dt"] in vec_b]
        # Centrados en el promedio de los tópicos de los dos runs: los promedios
        # de palabras apuntan todos para el mismo lado, y sin centrar dos tópicos
        # cualquiera dan un coseno de 0.7 u 0.8. Centrados, los que no tienen
        # nada que ver quedan cerca de 0 y vale el mismo umbral que con palabras.
        all_vectors = [*vec_a.values(), *vec_b.values()]
        mean = [sum(column) / len(all_vectors) for column in zip(*all_vectors)]
        vec_a = {k: [x - m for x, m in zip(v, mean)] for k, v in vec_a.items()}
        vec_b = {k: [x - m for x, m in zip(v, mean)] for k, v in vec_b.items()}
        similarity = lambda ra, rb: _dense_cosine(vec_a[ra["id_dt"]], vec_b[rb["id_dt"]])  # noqa: E731
    else:
        w_a = {r["id_dt"]: topic_weights(by_id_a.get(r["id_dt"], {"name_dt": ", ".join(r["words"])}))
               for r in rows_a}
        w_b = {r["id_dt"]: topic_weights(by_id_b.get(r["id_dt"], {"name_dt": ", ".join(r["words"])}))
               for r in rows_b}
        similarity = lambda ra, rb: _cosine(w_a[ra["id_dt"]], w_b[rb["id_dt"]])  # noqa: E731

    matrix = [[similarity(ra, rb) for rb in rows_b] for ra in rows_a]

    # Las columnas, en el orden de la mejor pareja de cada fila; las que no son
    # la mejor de nadie, al final por tamaño.
    order: list[int] = []
    for row in matrix:
        if row:
            best = max(range(len(row)), key=row.__getitem__)
            if best not in order:
                order.append(best)
    order += [j for j in range(len(rows_b)) if j not in order]
    rows_b = [rows_b[j] for j in order]
    matrix = [[row[j] for j in order] for row in matrix]

    def best_pairs(rows, others, values):
        pairs = []
        for i, row in enumerate(rows):
            if not others:
                break
            j = max(range(len(others)), key=lambda j: values(i, j))
            pairs.append({"topic": row, "match": others[j], "value": round(values(i, j), 4),
                          "shared": [w for w in row["words"][:10] if w in others[j]["words"][:10]]})
        return pairs

    pairs_a = best_pairs(rows_a, rows_b, lambda i, j: matrix[i][j])
    pairs_b = best_pairs(rows_b, rows_a, lambda i, j: matrix[j][i])
    # Mutuas: cada uno es el más parecido del otro y pasan el umbral. Contar
    # sólo un lado engaña: si los tópicos de A son casi todos iguales, todos
    # encuentran pareja en el mismo tópico de B.
    best_of_b = {p["topic"]["id_dt"]: p["match"]["id_dt"] for p in pairs_b}
    mutual = [p for p in pairs_a if p["value"] >= PAIR_THRESHOLD
              and best_of_b.get(p["match"]["id_dt"]) == p["topic"]["id_dt"]]
    return {"a": rows_a, "b": rows_b, "matrix": matrix,
            "pairs_a": pairs_a, "pairs_b": pairs_b, "mutual": mutual}


# ── Mapa de tópicos ───────────────────────────────────────────────────────────
EMBEDDING_PREFIX = "topic_embedding_"


def is_embedding(name_em: str) -> bool:
    """Si un método es una variante del mapa y no una métrica: no tiene un
    número para comparar, así que no va en la tabla ni en los gráficos."""
    return name_em.startswith(EMBEDDING_PREFIX)


def embedding_points(runs: list[dict], variant: str) -> list[dict]:
    """Un punto por tópico de los runs que tienen la variante: `{"key",
    "row", "vector"}`, con la fila de `topic_rows` para el hover y el tamaño."""
    points = []
    for run in runs:
        per_topic = (run["results"].get(variant) or {}).get("per_topic") or {}
        rows = {r["id_dt"]: r for r in run_topics(run)}
        for id_dt, value in per_topic.items():
            row = rows.get(id_dt) or {"id_dt": id_dt, "number": None, "words": value.get("words", []),
                                      "share": None, "is_outlier": False}
            points.append({"key": run["key"], "row": row, "vector": value["vector"]})
    return points


def project(vectors: list[list[float]], dims: int = 3) -> tuple[list[list[float]], list[float]]:
    """`(coordenadas, varianza)`: los vectores proyectados juntos con PCA a
    `dims` ejes, y qué fracción de la varianza explica cada eje.

    Juntos, porque el mapa tiene sentido sólo si todos los tópicos comparten
    ejes: si cambia la selección, cambia el mapa. Con numpy y no UMAP: no
    agrega dependencias al frontend y da siempre lo mismo.
    """
    import numpy as np

    x = np.asarray(vectors, dtype=float)
    x = x - x.mean(axis=0)
    _, s, vt = np.linalg.svd(x, full_matrices=False)
    dims = min(dims, vt.shape[0])
    coords = x @ vt[:dims].T
    total = float((s ** 2).sum()) or 1.0
    return coords.tolist(), [float(v) / total for v in (s[:dims] ** 2)]


# ── Cómo se hizo ──────────────────────────────────────────────────────────────
def setup_rows(runs: list[dict]) -> list[dict]:
    """Lo que hace distinto a cada run, una fila por aspecto:
    `{"group", "aspect", "values": {clave: texto}, "differs"}`.

    Cada hiperparámetro y cada evaluación es una fila aparte, para que el
    resaltado diga exactamente qué cambia. Un run que no tiene un
    hiperparámetro o una evaluación muestra "—".
    """
    def row(group, aspect, value_of, among=None):
        """`among` acota con qué runs se decide si la fila difiere."""
        values = {run["key"]: value_of(run) for run in runs}
        compared_values = {values[run["key"]] for run in runs if among is None or among(run)}
        return {"group": group, "aspect": aspect, "values": values,
                "differs": len(compared_values) > 1}

    def snapshot(run):
        snap = run["corpus"]["snapshot"]
        if not snap:
            return "sin snapshot (toda la base)"
        return f"{snap['name']} ({snap['messages']:,} mensajes)" if snap["messages"] else snap["name"]

    def steps(run):
        steps_ = run["corpus"]["pipeline"]["steps"]
        if steps_ is None:
            return "—"
        return " → ".join(f"{name} {version}" + (f" ({value_text(params)})" if params else "")
                          for name, version, params in steps_)

    def evaluation(name):
        def text(run):
            result = run["results"].get(name)
            if result is None:
                return run["status"].get(name) or "—"
            params = result.get("params")
            return f"versión {result.get('version')}" + (f" · {value_text(params)}" if params else "")
        return text

    rows = [
        row("Run", "Modelo", lambda run: run["model"] or "—"),
        row("Run", "Instancia", lambda run: run["instance"] or "—"),
        row("Run", "Tipo", lambda run: "entrenamiento" if run["is_training"] else "inferencia"),
        row("Run", "Fecha", lambda run: str(run["date"] or "—").replace("T", " ")[:16]),
        row("Run", "Grilla", lambda run: run["grid"] or "—"),
        row("Run", "Origen", lambda run: "importado" if run["imported"] else "propio"),
        row("Corpus", "Snapshot", snapshot),
        row("Corpus", "Filtros", lambda run: value_text(run["corpus"]["filters"]) if run["corpus"]["filters"]
            else "sin filtros"),
        row("Corpus", "Fuentes", lambda run: sources_text(run["corpus"]["sources"])),
        row("Corpus", "Pipeline", lambda run: run["corpus"]["pipeline"]["name"] or "—"),
        row("Corpus", "Pasos del pipeline", steps),
    ]
    # Un hiperparámetro difiere si cambia entre los runs que lo tienen. Con
    # modelos distintos, que uno no lo tenga es otro modelo, no otra decisión:
    # contarlo resaltaría casi todas las filas.
    keys = list(dict.fromkeys(key for run in runs for key in run["hyperparams"]))
    rows += [row("Hiperparámetro", key,
                 lambda run, key=key: value_text(run["hyperparams"][key])
                 if key in run["hyperparams"] else "—",
                 among=lambda run, key=key: key in run["hyperparams"]) for key in keys]
    methods = list(dict.fromkeys(name for run in runs for name in (*run["results"], *run["status"])))
    rows += [row("Evaluación", name, evaluation(name)) for name in methods]
    return rows


# ── Evaluaciones que faltan ───────────────────────────────────────────────────
# Los estados de una evaluación que no hace falta volver a encolar: terminada,
# o en camino. ERROR e INTERRUPTED sí, y la API los acepta como reintento.
PENDING = (READY, RUNNING)
SETTLED = (FINISHED, *PENDING)


def missing_evaluations(runs: list[dict], methods: list[str]) -> list[tuple]:
    """`[(clave, name_em), ...]`: lo que se puede encolar entre los runs
    propios evaluables y los métodos elegidos. Sin calcular, en ERROR o en
    INTERRUPTED."""
    return [(run["key"], name) for run in runs if run["evaluable"] for name in methods
            if run["status"].get(name) not in SETTLED]


def missing_imported(runs: list[dict], methods: list[str]) -> int:
    """Cuántas evaluaciones de los métodos elegidos les faltan a los runs
    importados. No se pueden calcular acá: sus mensajes no están en esta base."""
    return sum(1 for run in runs if run["imported"] for name in methods
               if name not in run["results"])


def outdated_evaluations(warnings: list[dict]) -> list[tuple]:
    """`[(clave, name_em), ...]`: los resultados propios con una versión más
    vieja que la más nueva entre los runs comparados, de los avisos de versión
    de `comparability`."""
    return [(key, w["method"]) for w in warnings
            if w["aspect"].startswith("Versión de ") for key in w.get("outdated", [])]


def status_counts(runs: list[dict], methods: list[str],
                  statuses: dict[tuple, str] | None = None) -> dict[str, int]:
    """Cuántas evaluaciones de los runs propios y los métodos elegidos están en
    cada estado. `statuses` es `{(id_r, name_em): status_ev}` de un `/evaluations`
    más nuevo que el de la carga; sin él, se usa el de cada run."""
    counts: dict[str, int] = {}
    for run in runs:
        if run["imported"]:
            continue
        for name in methods:
            if statuses is None:
                status = run["status"].get(name)
            else:
                status = statuses.get((run["key"][1], name))
            if status:
                counts[status] = counts.get(status, 0) + 1
    return counts


# ── Comparabilidad ────────────────────────────────────────────────────────────
def _groups(runs: list[dict], value_of, text_of) -> list[dict]:
    """Los runs agrupados por un valor: `[{"value": texto, "runs": [clave, ...]}]`,
    del grupo más grande al más chico. `value_of` devuelve el valor de un run,
    o `...` para dejarlo afuera."""
    groups: dict[str, dict] = {}
    for run in runs:
        value = value_of(run)
        if value is ...:
            continue
        group = groups.setdefault(_signature(value), {"value": text_of(value), "runs": []})
        group["runs"].append(run["key"])
    return sorted(groups.values(), key=lambda g: -len(g["runs"]))


def value_text(value) -> str:
    """Un valor para leer en un aviso o una celda: un dict como
    `clave = valor · ...`, `None` como `null` (igual que en el grid search)."""
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, dict):
        return " · ".join(f"{k} = {value_text(v)}" for k, v in value.items()) or "—"
    if isinstance(value, list):
        return ", ".join(value_text(v) for v in value)
    return str(value)



def sources_text(sources: list[dict] | None) -> str:
    """Las fuentes de un run en una línea, en texto plano: sólo las redes que
    entran, con cuántos foros si no son todos. Las que no aparecen no entran."""
    if sources is None:
        return "todas"
    parts = []
    for red in sources:
        included, total = len(red["forums"]), red["total"]
        if included:
            parts.append(f"{red['name_sm']} ({'todos' if included == total else f'{included} de {total}'})")
    return " · ".join(parts) or "ninguna"



def _warning(level: str, aspect: str, message: str, groups: list[dict], **extra) -> dict:
    return {"level": level, "aspect": aspect, "message": message, "groups": groups, **extra}


def comparability(runs: list[dict], methods: list[str]) -> list[dict]:
    """Lo que hace que los runs elegidos no sean del todo comparables, para
    avisar sin impedir la comparación.

    Cada aviso es `{"level", "aspect", "message", "groups"}`, donde `groups`
    son los runs agrupados por el valor que difiere. Sólo aparece un aviso
    cuando hay más de un grupo. Los de versión de un método traen además
    `method` y `outdated`: las claves de los runs propios con una versión más
    vieja que la más nueva, que se pueden recalcular.

    `methods` son los `name_em` que se están comparando: los avisos de método
    sólo miran esos.
    """
    warnings = []

    def check(level, aspect, message, value_of, text_of=value_text, **extra):
        groups = _groups(runs, value_of, text_of)
        if len(groups) > 1:
            warnings.append(_warning(level, aspect, message, groups, **extra))

    corpus = [run["corpus"] for run in runs]

    check(WARNING, "Snapshot",
          "Los runs no corren sobre el mismo corte del corpus.",
          lambda run: (run["corpus"]["snapshot"] or {}).get("name"),
          lambda name: name or "sin snapshot (toda la base)")
    # Mismo nombre y distinta cantidad: pasa con un run importado, cuyo
    # snapshot es de otra base aunque se llame igual.
    names = {(c["snapshot"] or {}).get("name") for c in corpus}
    if len(names) == 1 and None not in names:
        check(WARNING, "Mensajes del snapshot",
              "El snapshot se llama igual pero no tiene la misma cantidad de mensajes: "
              "puede ser otro corte con el mismo nombre.",
              lambda run: run["corpus"]["snapshot"]["messages"] or ...,
              lambda messages: f"{messages:,} mensajes")
    check(WARNING, "Filtros del corpus",
          "Los runs filtran distinto por fecha, idioma o confianza.",
          lambda run: run["corpus"]["filters"],
          lambda filters: value_text(filters) if filters else "sin filtros")
    check(WARNING, "Fuentes",
          "Los runs no incluyen las mismas redes y foros.",
          lambda run: run["corpus"]["sources"],
          sources_text)
    check(WARNING, "Pipeline",
          "Los runs no usan el mismo preprocesamiento.",
          lambda run: run["corpus"]["pipeline"]["name"])
    # Mismo nombre y otros pasos: un pipeline de otra base que se llama igual.
    # Sólo con los pasos de todos a la vista; un run sin ficha no los tiene.
    pipelines = {c["pipeline"]["name"] for c in corpus}
    if len(pipelines) == 1 and all(c["pipeline"]["steps"] is not None for c in corpus):
        check(WARNING, "Pasos del pipeline",
              "El pipeline se llama igual pero sus pasos o parámetros no coinciden.",
              lambda run: run["corpus"]["pipeline"]["steps"],
              lambda steps: " → ".join(
                  f"{name} {version}" + (f" ({value_text(params)})" if params else "")
                  for name, version, params in steps))

    for name_em in methods:
        with_method = [run for run in runs if name_em in run["results"]]
        versions = {run["key"]: run["results"][name_em].get("version") for run in with_method}
        known = [v for v in versions.values() if v is not None]
        newest = max(known, default=None)
        groups = _groups(with_method, lambda run: versions[run["key"]],
                         lambda version: f"versión {version}")
        if len(groups) > 1:
            old = [run for run in with_method if versions[run["key"]] != newest]
            outdated = [run["key"] for run in old if run["evaluable"]]
            if len(outdated) == len(old):
                fix = "Recalculá los de la versión vieja."
            elif outdated:
                fix = ("Recalculá los propios de la versión vieja; los importados los tiene "
                       "que recalcular su autor.")
            else:
                fix = "La versión vieja es de runs importados: los tiene que recalcular su autor."
            warnings.append(_warning(
                WARNING, f"Versión de {name_em}",
                "El método cambió de criterio entre un cálculo y otro: los números no se "
                f"comparan. {fix}",
                groups, method=name_em, outdated=outdated,
            ))
        groups = _groups(with_method, lambda run: run["results"][name_em].get("params"),
                         lambda params: value_text(params) if params else "sin parámetros")
        if len(groups) > 1:
            warnings.append(_warning(
                WARNING, f"Parámetros de {name_em}",
                "El método se calculó con parámetros distintos.", groups, method=name_em,
            ))

    # Uno solo para todas las métricas con pesos elegidas: el motivo es el mismo.
    weighted = [name for name in methods if name in WEIGHTED_METHODS]
    if weighted:
        with_weights = [run for run in runs if any(name in run["results"] for name in weighted)]
        groups = _groups(with_weights, lambda run: run["model"], value_text)
        if len(groups) > 1:
            warnings.append(_warning(
                WARNING, "Métricas con pesos entre modelos",
                f"{' y '.join(f'`{name}`' for name in weighted)} "
                f"{'usa' if len(weighted) == 1 else 'usan'} los pesos de las palabras, "
                "que cada modelo calcula a su manera (P(w|z) en BTM y el ETM, c-TF-IDF en "
                "BERTopic): entre modelos distintos no se comparan.",
                groups, methods=weighted,
            ))

    check(INFO, "Entrenamiento o inferencia",
          "Un run de inferencia evalúa otros textos con los tópicos de su instancia.",
          lambda run: run["is_training"],
          lambda training: "entrenamiento" if training else "inferencia")
    without_ficha = [run["key"] for run in runs if not run["has_ficha"]]
    if without_ficha:
        warnings.append(_warning(
            INFO, "Sin evaluaciones",
            "Estos runs no tienen ninguna evaluación terminada: su snapshot y su pipeline "
            "se comparan sólo por nombre.",
            [{"value": "sin ficha", "runs": without_ficha}],
        ))
    return warnings
