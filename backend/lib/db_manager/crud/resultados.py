"""El resultado de un modelo: tópicos y asignaciones de mensajes e hilos."""

from collections import Counter

from sqlalchemy import func, select
from sqlalchemy.dialects.mysql import insert as mysql_insert
from sqlalchemy.orm import Session

from ..models import DynamicTopic, Message, MessageTopic, ThreadTopic


def guardar_topicos(
    session: Session,
    id_r: int,
    topicos: list[dict],
) -> dict[int, int]:
    """Guarda los tópicos de un run y devuelve el mapa `topic_idx -> id_dt`.

    `topicos` es la salida de `BaseTopicModel.get_topics()`:
        [{"topic_id": 0, "words": [("palabra", 0.12), ...]}, ...]
    Un modelo puede sumar claves opcionales:
        "name":       nombre legible. Por defecto, las palabras unidas por comas.
        "description": qué abarca el tópico (los LLM la generan). Por defecto, NULL.
        "is_outlier": True para el tópico que agrupa lo que no cayó en ninguno
                      (en BERTopic, el -1). Es una marca informativa: no cambia
                      cómo se guarda ni obliga a nadie a excluirlo después.

    El mapa que devuelve es lo que necesita quien guarda las asignaciones: asocia
    el índice que usa el modelo con el `id_dt` de la base. Va por índice y no por
    posición, así que no importa en qué orden vengan los tópicos ni que el índice
    no arranque en 0 (el -1 de BERTopic).

    Es upsert por `(id_r, topic_idx_dt)`: guardar dos veces los mismos tópicos de
    un run los actualiza en vez de duplicarlos, y devuelve los mismos `id_dt`.

    No hace commit: el llamador agrupa esta función con las de las asignaciones
    en una sola transacción.
    """
    if not topicos:
        return {}

    filas = []
    vistos: set[int] = set()
    for t in topicos:
        idx = int(t["topic_id"])
        if idx in vistos:
            raise ValueError(f"El tópico {idx} viene repetido en el mismo run.")
        vistos.add(idx)

        palabras = [(str(w), float(peso)) for w, peso in t.get("words", [])]
        es_outlier = bool(t.get("is_outlier", False))
        nombre = (
            t.get("name")
            or ", ".join(w for w, _ in palabras)
            or ("Sin tópico" if es_outlier else f"Tópico {idx}")
        )
        if len(nombre) > 100:
            nombre = nombre[:97] + "..."
        descripcion = str(t.get("description") or "").strip() or None

        filas.append({
            "id_r": id_r,
            "topic_idx_dt": idx,
            "name_dt": nombre,
            "description_dt": descripcion,
            "keywords_dt": [[w, peso] for w, peso in palabras],
            "is_outlier_dt": es_outlier,
        })

    stmt = mysql_insert(DynamicTopic).values(filas)
    stmt = stmt.on_duplicate_key_update(
        name_dt=stmt.inserted.name_dt,
        description_dt=stmt.inserted.description_dt,
        keywords_dt=stmt.inserted.keywords_dt,
        is_outlier_dt=stmt.inserted.is_outlier_dt,
    )
    session.execute(stmt)

    filas_guardadas = session.execute(
        select(DynamicTopic.topic_idx_dt, DynamicTopic.id_dt)
        .where(DynamicTopic.id_r == id_r, DynamicTopic.topic_idx_dt.in_(vistos))
    ).all()
    return {idx: id_dt for idx, id_dt in filas_guardadas}


def hilos_de_mensajes(session: Session, ids_m: list[int]) -> dict[int, int]:
    """Mapea id_m a id_t para una lista de mensajes.

    Se fracciona la lista internamente para no exceder los límites
    de tamaño de paquete de MySQL (ej. max_allowed_packet) al armar un
    `IN (...)` muy grande si el modelo procesó cientos de miles de textos.
    """
    if not ids_m:
        return {}

    resultado = {}
    tamano_lote = 10000
    for i in range(0, len(ids_m), tamano_lote):
        lote_ids = ids_m[i:i + tamano_lote]
        filas = (
            session.query(Message.id_m, Message.id_t)
            .filter(Message.id_m.in_(lote_ids))
            .all()
        )
        resultado.update({fila.id_m: fila.id_t for fila in filas})
    
    return resultado


def guardar_asignaciones_mensajes(
    session: Session,
    asignaciones: list[tuple[int, int, float]],
) -> None:
    """Guarda la distribución documento-tópico en `message_dt`.

    `asignaciones` es una lista de `(id_m, id_dt, probabilidad)`. El llamador
    la construye a partir de la matriz P(z|d) devuelta por `transform()` y
    el mapa `topic_id_local -> id_dt` de `guardar_topicos`.

    Usa upsert (`INSERT ... ON DUPLICATE KEY UPDATE`): si el run se reintenta
    después de un ERROR a mitad del guardado, no rompe contra la PK compuesta
    `(id_m, id_dt)` sino que actualiza la probabilidad con el valor nuevo.

    No hace commit.
    """
    if not asignaciones:
        return

    filas = [
        {"id_m": id_m, "id_dt": id_dt, "probability_mdt": float(prob)}
        for id_m, id_dt, prob in asignaciones
    ]
    tamano_lote = 10000
    for i in range(0, len(filas), tamano_lote):
        lote = filas[i:i + tamano_lote]
        stmt = mysql_insert(MessageTopic).values(lote)
        stmt = stmt.on_duplicate_key_update(
            probability_mdt=stmt.inserted.probability_mdt,
        )
        session.execute(stmt)


def guardar_asignaciones_hilos(
    session: Session,
    asignaciones: list[tuple[int, int, float]],
) -> None:
    """Guarda la distribución tópico-hilo en `thread_dt`.

    `asignaciones` es una lista de `(id_t, id_dt, probabilidad)`. El llamador
    calcula el promedio de `probability_mdt` de los mensajes de cada hilo;
    este CRUD solo inserta.

    Usa upsert para ser seguro a reintentos, igual que
    `guardar_asignaciones_mensajes`.

    No hace commit.
    """
    if not asignaciones:
        return

    filas = [
        {"id_t": id_t, "id_dt": id_dt, "probability_tdt": float(prob)}
        for id_t, id_dt, prob in asignaciones
    ]
    tamano_lote = 10000
    for i in range(0, len(filas), tamano_lote):
        lote = filas[i:i + tamano_lote]
        stmt = mysql_insert(ThreadTopic).values(lote)
        stmt = stmt.on_duplicate_key_update(
            probability_tdt=stmt.inserted.probability_tdt,
        )
        session.execute(stmt)


def guardar_resultado_modelo(
    session: Session,
    id_r: int,
    topicos: list[dict],
    asignaciones: list[tuple[int, int, float]],
    derivar_hilos: bool = True,
) -> dict[str, int]:
    """Guarda el resultado de un modelo de tópicos para un run.

    Es lo que hacen, con el mismo resultado, el orquestador de procesamiento
    (modelo corrido acá) y el importador de la API (modelo corrido en el cluster).

    - `topicos`: formato de `BaseTopicModel.get_topics()` (ver `guardar_topicos`).
    - `asignaciones`: `(id_m, topic_idx, score)` por mensaje, donde `topic_idx` es
      el índice que usa el modelo, no el `id_dt`.
    - `derivar_hilos`: si además se calcula `thread_dt`. Por hilo se guarda, para
      cada tópico, la suma de los scores de sus mensajes asignados a ese tópico
      dividida por la cantidad de mensajes del hilo que tienen asignación.

    Raises:
        ValueError: Si hay IDs de mensaje duplicados en `asignaciones`, si alguna
            asignación usa un tópico que no está en `topicos`, o algún `id_m` no
            existe en esta base (un resultado hecho sobre otra copia del corpus).
            Se chequea antes de escribir nada.

    No hace commit. Devuelve cuántas filas se guardaron de cada cosa.
    """
    ids_m = [int(id_m) for id_m, _, _ in asignaciones]
    if len(set(ids_m)) != len(ids_m):
        duplicados = sorted(
            {id_m for id_m, cnt in Counter(ids_m).items() if cnt > 1}
        )
        raise ValueError(
            f"Las asignaciones contienen IDs de mensaje duplicados "
            f"(por ejemplo {duplicados[:5]})."
        )

    declarados = {int(t["topic_id"]) for t in topicos}
    sin_declarar = sorted({int(idx) for _, idx, _ in asignaciones} - declarados)
    if sin_declarar:
        raise ValueError(
            f"Hay mensajes asignados a los tópicos {sin_declarar}, que no figuran entre "
            "los tópicos del resultado. Resultado inconsistente."
        )

    id_m_a_id_t = hilos_de_mensajes(session, ids_m)
    faltan = [id_m for id_m in ids_m if id_m not in id_m_a_id_t]
    if faltan:
        raise ValueError(
            f"{len(faltan)} mensajes del resultado no existen en esta base (por ejemplo "
            f"{faltan[:5]}). ¿El modelo se corrió sobre otra copia del corpus?"
        )

    mapa_dt = guardar_topicos(session, id_r, topicos)

    asig_mensajes = [
        (int(id_m), mapa_dt[int(idx)], float(score)) for id_m, idx, score in asignaciones
    ]
    guardar_asignaciones_mensajes(session, asig_mensajes)

    asig_hilos: list[tuple[int, int, float]] = []
    if derivar_hilos:
        suma: dict[tuple[int, int], float] = {}
        mensajes_por_hilo: Counter = Counter()
        for id_m, id_dt, score in asig_mensajes:
            id_t = id_m_a_id_t[id_m]
            suma[(id_t, id_dt)] = suma.get((id_t, id_dt), 0.0) + score
            mensajes_por_hilo[id_t] += 1
        asig_hilos = [
            (id_t, id_dt, total / mensajes_por_hilo[id_t])
            for (id_t, id_dt), total in suma.items()
        ]
        guardar_asignaciones_hilos(session, asig_hilos)

    return {
        "topicos": len(mapa_dt),
        "asig_mensajes": len(asig_mensajes),
        "asig_hilos": len(asig_hilos),
    }


def contar_topicos_de_run(session: Session, id_r: int) -> int:
    """Cuántos tópicos tiene guardados un run."""
    return session.query(func.count(DynamicTopic.id_dt)).filter(DynamicTopic.id_r == id_r).scalar()
