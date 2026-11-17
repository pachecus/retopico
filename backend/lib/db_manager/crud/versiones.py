"""Textos preprocesados (`message_version`) y el alcance de un run: qué mensajes le tocan."""

import random
from datetime import date, datetime, time

from sqlalchemy import func
from sqlalchemy.dialects.mysql import insert as mysql_insert
from sqlalchemy.orm import Session

from ...dominio import params_run
from ..models import (
    Forum, Message, MessageVersion, PreprocessingPipeline, Run, SocialMedia, Thread,
)
from .mensajes_lectura import (
    CANDIDATOS_POR_MENSAJE, _filtrar_por_foros, _filtrar_por_idioma,
    _filtrar_por_probabilidad, _query_mensajes_filtrados,
)


# ============================================================
# MESSAGE VERSION
# ============================================================

# El puente entre un `run` y `lib/preprocessing`: qué mensajes le tocan y
# dónde queda el resultado. La lógica de limpieza en sí (aplicar los pasos)
# no vive acá — de esta capa solo sale y entra data, quien llama decide qué
# hacer con `pipeline.aplicar()` en el medio.

# --- Lectura ---

def run_language_filters(run: Run) -> dict:
    """Filtro de idioma y confianza guardado en `params_r`, con las mismas
    claves que los endpoints de mensajes: "idiomas" (lista, puede traer
    `IDIOMA_SIN_DETECTAR`), "prob_min" y "prob_max". Todas opcionales.

    Devuelve `{'idiomas', 'prob_min', 'prob_max'}` con None en lo que no esté,
    listo para pasar por nombre a `_query_mensajes_filtrados` y compañía.
    """
    params = params_run.params_de(run)
    return {
        "idiomas": params_run.idiomas(params) or None,
        "prob_min": params_run.prob_min(params),
        "prob_max": params_run.prob_max(params),
    }


def _filter_by_run_language(query, run: Run):
    """Aplica a una query sobre `messages` el filtro de idioma del run. Así
    el orquestador local procesa el mismo universo que el CSV que se exporta
    para el cluster."""
    filtros = run_language_filters(run)
    query = _filtrar_por_idioma(query, filtros["idiomas"])
    return _filtrar_por_probabilidad(query, filtros["prob_min"], filtros["prob_max"])


def run_forum_filter(run: Run) -> dict:
    """Filtro de fuentes guardado en `params_r`: "foros", la lista de `id_f`
    que entran en el run. Sin la clave entran todos, que es como corren los
    runs anteriores a este filtro.

    Devuelve `{'foros': ...}` y no la lista suelta para pasarlo por nombre
    junto a `run_language_filters`.
    """
    return {"foros": params_run.foros(params_run.params_de(run))}


def _filter_by_run_forums(query, run: Run):
    """Aplica a una query sobre `messages` el filtro de fuentes del run. Mismo
    motivo que `_filter_by_run_language`: que el orquestador local, el conteo
    y el CSV del cluster vean el mismo universo."""
    return _filtrar_por_foros(query, run_forum_filter(run)["foros"])


def mensajes_para_run(session: Session, run: Run):
    """Mensajes que le corresponden a un run de preprocesamiento.

    Dos filtros independientes, como documenta el README del orquestador:
    el snapshot (`run.id_ss`) dice qué había cargado y corta por `id_m`
    (orden de inserción); `params_r` dice qué ventana temporal usar y corta
    por `date_m`. Ninguno de los dos implica el otro, y un run puede no
    tener ninguno (corre contra todo el corpus).

    `params_r` es JSON de forma libre; las claves que esta función entiende
    son "fecha_inicio" / "fecha_fin" (mismo nombre que ya usan los filtros
    del sandbox), ambas opcionales. Llegan como string "YYYY-MM-DD" (así las
    guarda el frontend con `date.isoformat()`), así que se llevan a límites
    de día -00:00:00 y 23:59:59.999999- antes de comparar contra `date_m`,
    mismo criterio que `_query_mensajes_filtrados`. Sin esto, "fecha_fin"
    comparaba un DATETIME contra la fecha pelada (medianoche) y descartaba
    casi todos los mensajes del último día del rango.

    `params_r` también puede traer "idiomas" / "prob_min" / "prob_max" (ver
    `run_language_filters`): se aplican igual que en `/mensajes/*`. Y "foros"
    (ver `run_forum_filter`), que deja sólo los mensajes de esos foros.

    Excluye por outer join los mensajes que ya tienen una versión para este
    pipeline (`run.id_pp`): un run interrumpido que se retoma no debería
    reprocesar lo que ya quedó guardado, y con 12,5M de mensajes en juego
    eso no es un detalle menor.

    Devuelve la Query sin materializar (no `.all()`): con ese volumen, quien
    la consuma debería iterarla con `.yield_per()` en vez de traerla entera
    a memoria.
    """
    query = (
        session.query(Message)
        .outerjoin(
            MessageVersion,
            (MessageVersion.id_m == Message.id_m)
            & (MessageVersion.id_pp == run.id_pp),
        )
        .filter(MessageVersion.id_m.is_(None))
    )

    if run.id_ss is not None:
        query = query.filter(Message.id_m <= run.snapshot_1.max_id_m_ss)

    params = params_run.params_de(run)
    if params_run.fecha_inicio(params):
        # Fuerza la hora a 00:00:00, mismo criterio que _query_mensajes_filtrados.
        inicio_dia = datetime.combine(date.fromisoformat(params_run.fecha_inicio(params)), time.min)
        query = query.filter(Message.date_m >= inicio_dia)
    if params_run.fecha_fin(params):
        # Fuerza la hora a 23:59:59.999999: si no, un date_m con hora >00:00
        # ese día queda afuera al comparar contra la fecha "pelada".
        fin_dia = datetime.combine(date.fromisoformat(params_run.fecha_fin(params)), time.max)
        query = query.filter(Message.date_m <= fin_dia)

    query = _filter_by_run_language(query, run)
    query = _filter_by_run_forums(query, run)

    # order_by determinístico: no es solo prolijidad, hace que paginar con
    # LIMIT (ver `_ejecutar_preprocesamiento` en main.py) resuelva por el
    # índice de la PK en vez de un orden arbitrario que puede cambiar entre
    # llamadas y saltear o repetir filas de una vuelta a la otra.
    return query.order_by(Message.id_m)


def mensajes_limpios_para_run(session: Session, run: Run):
    """Textos ya preprocesados que le corresponden a un run de modelado.

    Devuelve filas `(id_m, id_t, clean_message_mv)` desde `message_versions` y
    `messages`, aplicando los mismos filtros de scope que `mensajes_para_run`:

    - Snapshot (`run.id_ss`): corta por `id_m <= max_id_m_ss`.
    - Fechas (`params_r['fecha_inicio'/'fecha_fin']`): corta por `date_m` del
      mensaje original, con los mismos límites de día que el resto del sistema.
    - Idioma y confianza (`params_r['idiomas'/'prob_min'/'prob_max']`): los
      de `run_language_filters`, sobre el mensaje original.
    - Fuentes (`params_r['foros']`): los foros de `run_forum_filter`.
    - Pipeline (`run.id_pp`): solo las versiones generadas por ese pipeline.
    - Excluye filas con `clean_message_mv` NULL o vacío: textos que no
      sobrevivieron al preprocesamiento no aportan biterms ni embeddings.

    El orquestador materializa con `.all()` y desempaqueta:
        rows     = crud.mensajes_limpios_para_run(session, run).all()
        ids      = [r.id_m for r in rows]
        ids_hilo = [r.id_t for r in rows]
        texts    = [r.clean_message_mv for r in rows]

    No usa yield_per: el modelo necesita el corpus entero en memoria para
    calcular la matriz de co-ocurrencias. Si el corpus fuera demasiado grande
    para RAM habrá que revisar esta decisión.
    """
    query = (
        session.query(
            MessageVersion.id_m,
            Message.id_t,
            MessageVersion.clean_message_mv,
        )
        .join(Message, Message.id_m == MessageVersion.id_m)
        .filter(MessageVersion.id_pp == run.id_pp)
        .filter(
            MessageVersion.clean_message_mv.isnot(None),
            MessageVersion.clean_message_mv != "",
        )
    )

    if run.id_ss is not None:
        query = query.filter(Message.id_m <= run.snapshot_1.max_id_m_ss)

    params = params_run.params_de(run)
    if params_run.fecha_inicio(params):
        # Fuerza la hora a 00:00:00, mismo criterio que mensajes_para_run.
        inicio_dia = datetime.combine(date.fromisoformat(params_run.fecha_inicio(params)), time.min)
        query = query.filter(Message.date_m >= inicio_dia)
    if params_run.fecha_fin(params):
        # Fuerza la hora a 23:59:59.999999.
        fin_dia = datetime.combine(date.fromisoformat(params_run.fecha_fin(params)), time.max)
        query = query.filter(Message.date_m <= fin_dia)

    query = _filter_by_run_language(query, run)
    query = _filter_by_run_forums(query, run)

    # ORDER BY determinístico: garantiza que zip(ids, texts) y zip(ids, p_zd)
    # sean consistentes si la query se ejecuta dos veces en el mismo run.
    return query.order_by(MessageVersion.id_m)


def cobertura_preprocesamiento(
    session: Session,
    id_pp: int,
    id_ss: int | None = None,
    fecha_inicio=None,
    fecha_fin=None,
    idiomas: list[str] | None = None,
    prob_min: float | None = None,
    prob_max: float | None = None,
    foros: list[int] | None = None,
) -> dict:
    """Sobre el mismo scope que usaría un run (snapshot + rango de fechas +
    idioma y confianza + foros), cuenta cuántos mensajes ya tienen
    `MessageVersion` para `id_pp` contra el total del scope.

    Pensada para reporte (¿ya está todo procesado?), no para fila-por-fila
    como `mensajes_para_run` — de ahí que comparta la misma base
    (`_query_mensajes_filtrados`) en vez de reusar esa función: acá interesan
    dos conteos, no la lista de mensajes pendientes.

    Devuelve `{'total': N, 'ya_procesados': M}`. El caller (el endpoint de
    export) decide con esto si `preprocesamiento_ya_aplicado` va en `true`
    (M == N, y N > 0) o `false`.
    """
    base = _query_mensajes_filtrados(
        session, fecha_inicio, fecha_fin, id_sm=None, id_ss=id_ss,
        idiomas=idiomas, prob_min=prob_min, prob_max=prob_max, foros=foros,
    )
    total = base.count()
    ya_procesados = (
        base
        .join(MessageVersion, (MessageVersion.id_m == Message.id_m) & (MessageVersion.id_pp == id_pp))
        .count()
    )
    return {"total": total, "ya_procesados": ya_procesados}


def contar_ids_en_alcance(
    session: Session,
    ids_m: list[int],
    id_ss: int | None = None,
    fecha_inicio=None,
    fecha_fin=None,
    idiomas: list[str] | None = None,
    prob_min: float | None = None,
    prob_max: float | None = None,
    foros: list[int] | None = None,
) -> int:
    """Cuántos de `ids_m` (sin repetidos) entran en el scope de un run, el mismo
    que exporta el CSV. Quien llama pasa lotes chicos: va en un `IN`."""
    return (
        _query_mensajes_filtrados(
            session, fecha_inicio, fecha_fin, id_sm=None, id_ss=id_ss,
            idiomas=idiomas, prob_min=prob_min, prob_max=prob_max, foros=foros,
        )
        .filter(Message.id_m.in_(ids_m))
        .count()
    )


def preprocessing_coverage(session: Session):
    """Cuántos mensajes tiene procesados cada pipeline, sobre todo el corpus.

    Filas `(id_pp, name_pp, processed)`, sólo de los pipelines que tienen
    alguna versión guardada. El GROUP BY va sobre `message_versions` y el
    nombre se trae después con un join a una tabla chica, así no se agrupa
    arrastrando el texto del pipeline.
    """
    counts = (
        session.query(
            MessageVersion.id_pp.label("id_pp"),
            func.count(MessageVersion.id_m).label("processed"),
        )
        .group_by(MessageVersion.id_pp)
        .subquery()
    )
    return (
        session.query(counts.c.id_pp, PreprocessingPipeline.name_pp, counts.c.processed)
        .join(PreprocessingPipeline, PreprocessingPipeline.id_pp == counts.c.id_pp)
        .order_by(counts.c.processed.desc())
        .all()
    )


def _query_mensajes_procesados(
    session: Session,
    id_pp: int,
    fecha_inicio=None,
    fecha_fin=None,
    id_sm: int | None = None,
):
    """Base compartida: mensajes que ya tienen una versión limpia para el
    pipeline `id_pp` dado, con los mismos filtros que `_query_mensajes_filtrados`
    (fecha, red social).

    Igual que en `_query_mensajes_filtrados`: los joins hacia thread/forum
    se agregan SOLO si hay que filtrar por red social. Sin `id_sm` no aportan
    nada (todo mensaje procesado cuelga de alguna red) pero obligan al
    optimizador a entrar por ahí en vez de por `ix_messages_date_m` o por el
    índice de `id_pp` en `message_versions`.
    """
    query = (
        session.query(Message.id_m)
        .join(MessageVersion, (MessageVersion.id_m == Message.id_m) & (MessageVersion.id_pp == id_pp))
    )
    if id_sm is not None:
        query = (
            query
            .join(Thread, Thread.id_t == Message.id_t)
            .join(Forum, Forum.id_f == Thread.id_f)
            .filter(Forum.id_sm == id_sm)
        )
    if fecha_inicio is not None:
        inicio_dia = datetime.combine(fecha_inicio, time.min)
        query = query.filter(Message.date_m >= inicio_dia)
    if fecha_fin is not None:
        fin_dia = datetime.combine(fecha_fin, time.max)
        query = query.filter(Message.date_m <= fin_dia)
    return query


def contar_mensajes_procesados(
    session: Session,
    id_pp: int,
    fecha_inicio=None,
    fecha_fin=None,
    id_sm: int | None = None,
):
    """Cantidad de mensajes ya procesados por el pipeline `id_pp`, dentro del
    filtro dado. Análogo a `contar_mensajes_filtrados` pero acotado a lo que
    ya tiene `message_versions` para ese pipeline (universo del sandbox)."""
    return _query_mensajes_procesados(session, id_pp, fecha_inicio, fecha_fin, id_sm).count()


def _elegir_ids_procesados_al_azar(
    session: Session,
    id_pp: int,
    fecha_inicio=None,
    fecha_fin=None,
    id_sm: int | None = None,
    cantidad: int = 10,
) -> list[int]:
    """Análogo a `_elegir_ids_al_azar` pero acotado a mensajes ya procesados
    por `id_pp`. Mismo motivo: ORDER BY RAND() sobre el universo de
    `message_versions` para este pipeline exige generar un número aleatorio
    por fila candidata y ordenarlas todas, y acá encima el candidato sale de
    un JOIN. Sortear ids en el rango de la PK y buscarlos directo evita eso.

    El corpus procesado por un pipeline dado suele ser un subconjunto de
    `messages` (rara vez el 100% ya corrió) — por eso el fallback a RAND()
    sobre filtros muy chicos/selectivos sigue siendo necesario acá también.
    """
    max_id = session.query(func.max(Message.id_m)).scalar()
    if max_id is None:
        return []

    cuantos = min(cantidad * CANDIDATOS_POR_MENSAJE, max_id)
    candidatos = random.sample(range(1, max_id + 1), cuantos)

    ids = [
        fila[0]
        for fila in _query_mensajes_procesados(session, id_pp, fecha_inicio, fecha_fin, id_sm)
        .filter(Message.id_m.in_(candidatos))
        .limit(cantidad)
        .all()
    ]
    if len(ids) >= cantidad:
        return ids

    return [
        fila[0]
        for fila in _query_mensajes_procesados(session, id_pp, fecha_inicio, fecha_fin, id_sm)
        .order_by(func.rand())
        .limit(cantidad)
        .all()
    ]


def muestrear_comparacion_mensajes(
    session: Session,
    id_pp: int,
    fecha_inicio=None,
    fecha_fin=None,
    id_sm: int | None = None,
    cantidad: int = 10,
):
    """
    Muestra aleatoria de mensajes ya procesados por el pipeline `id_pp`,
    devolviendo el texto original (`message_m`) y el limpio
    (`clean_message_mv`) lado a lado, para el split-screen del sandbox.

    Dos pasos, mismo patrón que `muestrear_mensajes`: primero se eligen los
    `id_m` (columna angosta, indexada) con `_elegir_ids_procesados_al_azar`,
    después se trae el detalle completo — acá con dos TEXT (`message_m` y
    `clean_message_mv`) — solo para esas filas.
    """
    ids_muestreados = _elegir_ids_procesados_al_azar(
        session, id_pp, fecha_inicio, fecha_fin, id_sm, cantidad
    )
    if not ids_muestreados:
        return []

    return (
        session.query(
            Message.id_m,
            SocialMedia.name_sm.label("red_social"),
            Forum.name_f.label("foro"),
            Thread.name_t.label("thread"),
            Message.date_m.label("fecha"),
            Message.message_m.label("mensaje_original"),
            MessageVersion.clean_message_mv.label("mensaje_limpio"),
            MessageVersion.date_mv.label("fecha_procesado"),
        )
        .join(Thread, Thread.id_t == Message.id_t)
        .join(Forum, Forum.id_f == Thread.id_f)
        .join(SocialMedia, SocialMedia.id_sm == Forum.id_sm)
        .join(MessageVersion, (MessageVersion.id_m == Message.id_m) & (MessageVersion.id_pp == id_pp))
        .filter(Message.id_m.in_(ids_muestreados))
        .all()
    )

# --- Creación ---

def guardar_versiones_mensajes(
    session: Session,
    id_pp: int,
    versiones: list[tuple[int, str]],
) -> None:
    """Guarda en bloque el resultado de correr un pipeline sobre mensajes.

    `versiones` es una lista de `(id_m, clean_message_mv)`. Solo texto: los
    embeddings no se guardan en la base, viven en archivos asociados al run
    que los generó.

    Es upsert (`INSERT ... ON DUPLICATE KEY UPDATE`) y no un INSERT liso
    porque la PK compuesta es `(id_m, id_pp)`: si el run se reintenta sobre
    un mensaje que ya se había guardado, un INSERT normal rompería contra
    esa PK. Va en un solo statement multi-fila en vez de un loop de
    `session.merge()` porque a la escala de este backfill (millones de
    filas) esa diferencia sí importa.

    No hace commit: quien llama decide cada cuántos mensajes cierra el lote.
    """
    if not versiones:
        return

    filas = [
        {
            "id_m": id_m,
            "id_pp": id_pp,
            "clean_message_mv": clean_message_mv,
            "date_mv": func.now(),
        }
        for id_m, clean_message_mv in versiones
    ]
    stmt = mysql_insert(MessageVersion).values(filas)
    stmt = stmt.on_duplicate_key_update(
        clean_message_mv=stmt.inserted.clean_message_mv,
        date_mv=stmt.inserted.date_mv,
    )
    session.execute(stmt)
