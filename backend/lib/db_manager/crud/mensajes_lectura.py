"""Mensajes (`message`): búsqueda, filtros, conteo, muestreo y exportación."""

import random
from collections import Counter
from datetime import datetime, time

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from ..models import Forum, Message, MessageVersion, Snapshot, SocialMedia, Thread


# ============================================================
# MESSAGE
# ============================================================

# --- Lectura ---

def _ultima_version_limpia():
    """Subquery correlacionada: el `clean_message_mv` más reciente de un mensaje.

    El texto limpio no vive en `messages` sino en `message_versions`, con una
    fila por pipeline de preprocesamiento aplicado. Devuelve NULL si el mensaje
    todavía no fue preprocesado.

    Ordena por `date_mv`, que registra cuándo se procesó ese mensaje con ese
    pipeline. La fecha no puede salir del pipeline: el mismo pipeline se aplica
    a distintos conjuntos de mensajes en distintos momentos.
    """
    return (
        select(MessageVersion.clean_message_mv)
        .where(MessageVersion.id_m == Message.id_m)
        .order_by(MessageVersion.date_mv.desc())
        .limit(1)
        .correlate(Message)
        .scalar_subquery()
    )


def listar_mensajes_de_thread(session: Session, id_t: int, limit: int = 20, offset: int = 0):
    """
    Mensajes paginados de un thread, ordenados por fecha ascendente.

    Devuelve el texto original (`mensaje`) y, si ya fue preprocesado, su
    versión limpia más reciente (`mensaje_limpio`, NULL si no la tiene).
    """
    return (
        session.query(
            Message.id_m,
            Message.date_m,
            Message.message_m.label("mensaje"),
            _ultima_version_limpia().label("mensaje_limpio"),
        )
        .filter(Message.id_t == id_t)
        .order_by(Message.date_m.asc())
        .limit(limit)
        .offset(offset)
        .all()
    )


def buscar_en_mensajes(session: Session, termino: str, limite: int = 50):
    """
    Busca `termino` dentro del texto original del mensaje (LIKE %termino%) y
    lo devuelve junto con su contexto (red social, foro, thread).

    Busca sobre `message_m` y no sobre el texto limpio a propósito: el limpio
    solo existe para los mensajes ya preprocesados, así que buscar ahí dejaría
    afuera a todos los demás.
    """
    patron = f"%{termino}%"
    return (
        session.query(
            Message.id_m,
            SocialMedia.name_sm.label("red_social"),
            Forum.name_f.label("foro"),
            Thread.name_t.label("thread"),
            Message.date_m.label("fecha"),
            Message.message_m.label("mensaje"),
        )
        .join(Thread, Thread.id_t == Message.id_t)
        .join(Forum, Forum.id_f == Thread.id_f)
        .join(SocialMedia, SocialMedia.id_sm == Forum.id_sm)
        .filter(Message.message_m.like(patron))
        .order_by(Message.date_m.desc())
        .limit(limite)
        .all()
    )


def total_mensajes(session: Session) -> int:
    """Para el resumen de fin de corrida."""
    return session.query(func.count(Message.id_m)).scalar() or 0


def mensajes_existentes(session: Session, id_t: int,
                        ventana: tuple[datetime, datetime]) -> Counter:
    """Cuántas veces está guardado cada `(texto, fecha)` de un hilo, dentro de
    la ventana.

    Un **conteo** y no un conjunto: seis personas distintas pueden escribir lo
    mismo en el mismo segundo —el ritual del primer comentario— y son seis
    mensajes reales. Un conjunto los colapsaría a uno. Hay 11.908 casos así en
    el corpus.

    Acotado a la ventana porque sólo se insertan mensajes de la ventana. Va
    por `ix_messages_thread_fecha`.
    """
    inicio, fin = ventana
    filas = (
        session.query(Message.message_m, Message.date_m)
        .filter(Message.id_t == id_t,
                Message.date_m >= inicio, Message.date_m < fin)
        .all()
    )
    return Counter((f.message_m, f.date_m) for f in filas)


# Valor con el que el frontend pide "los que todavía no tienen idioma
# detectado". No es un código de idioma —no puede serlo: eso en la base es
# `language_m IS NULL`, y NULL no viaja en un query string—, así que se acuerda
# una etiqueta y se traduce acá. Está en crud y no en la API porque es la capa
# que sabe qué significa NULL en esta columna.
IDIOMA_SIN_DETECTAR = "sin_detectar"


def _filtrar_por_idioma(query, idiomas: list[str] | None):
    """Agrega el filtro de idioma(s) a una query sobre `messages`.

    `idiomas` en None o vacío = sin filtro (todos, detectados o no). Con lista,
    entra `language_m IN (...)`; si adentro viene `IDIOMA_SIN_DETECTAR`, se suma
    `language_m IS NULL` por OR, para poder pedir "español o todavía sin
    detectar" en una sola consulta.

    El `IN` va con la lista completa y no como varios OR: así el optimizador lo
    resuelve como un conjunto de rangos sobre `ix_messages_language_m` en vez de
    evaluar condición por condición.
    """
    if not idiomas:
        return query

    codigos = [i for i in idiomas if i != IDIOMA_SIN_DETECTAR]
    quiere_nulos = IDIOMA_SIN_DETECTAR in idiomas

    if codigos and quiere_nulos:
        return query.filter(
            or_(Message.language_m.in_(codigos), Message.language_m.is_(None))
        )
    if codigos:
        return query.filter(Message.language_m.in_(codigos))
    return query.filter(Message.language_m.is_(None))


def _filtrar_por_probabilidad(query, prob_min: float | None, prob_max: float | None):
    """Acota por la confianza de la detección de idioma.

    Ojo con una consecuencia que no es obvia: filtrar por probabilidad **deja
    afuera los mensajes que no tienen ninguna** (`language_probability_m IS
    NULL`), porque NULL no cumple ni `>=` ni `<=`. Eso incluye a los que todavía
    no pasaron por la detección y a los que quedaron de una corrida vieja que
    guardaba el idioma sin la confianza. Es el comportamiento correcto —no se
    puede afirmar que estén dentro del rango— pero conviene que el frontend lo
    diga, porque combinar "sin detectar" con un rango de probabilidad devuelve
    cero filas y parece un error.
    """
    if prob_min is not None:
        query = query.filter(Message.language_probability_m >= prob_min)
    if prob_max is not None:
        query = query.filter(Message.language_probability_m <= prob_max)
    return query


def _filtrar_por_foros(query, foros: list[int] | None, unir_thread: bool = True):
    """Acota una query sobre `messages` a los foros dados (`id_f`).

    `foros` en None = sin filtro. Una lista vacía NO es "todos": no deja pasar
    nada, que es lo que dice. Es distinto de `_filtrar_por_idioma` a propósito:
    acá la lista es de incluidos, y leer "ninguno" como "todos" haría correr
    sobre el corpus entero un run al que se le sacaron todas las fuentes. Un
    `id_f` que ya no existe no rompe nada: no matchea ningún hilo.

    Alcanza con unir `thread`: `thread.id_f` ya es la FK, así que ni `forum` ni
    `social_media` entran al plan. Y la unión va sólo cuando hay filtro, por lo
    que explica `_query_mensajes_filtrados`. `unir_thread=False` es para quien
    ya la tiene puesta.
    """
    if foros is None:
        return query
    if unir_thread:
        query = query.join(Thread, Thread.id_t == Message.id_t)
    return query.filter(Thread.id_f.in_(foros))


def foros_inexistentes(session: Session, foros: list[int]) -> list[int]:
    """Cuáles de estos `id_f` no están en la base, ordenados. Para rechazar un
    run que nace apuntando a un foro que no existe, en vez de dejarlo correr
    sobre menos fuentes de las que dice."""
    if not foros:
        return []
    existentes = {
        fila[0] for fila in session.query(Forum.id_f).filter(Forum.id_f.in_(foros))
    }
    return sorted(set(foros) - existentes)


def _query_mensajes_filtrados(
    session: Session,
    fecha_inicio=None,
    fecha_fin=None,
    id_sm: int | None = None,
    id_ss: int | None = None,
    idiomas: list[str] | None = None,
    prob_min: float | None = None,
    prob_max: float | None = None,
    foros: list[int] | None = None,
    ):
    """Base compartida de filtros para el muestreo y el conteo. Sin columnas
    todavía: cada llamador decide qué traer (ver `muestrear_mensajes`).

    Los joins hacia thread/forum se agregan SOLO si hay que filtrar por red
    social. Cuando no se filtra no aportan nada —todo mensaje cuelga de alguna
    red— pero cambian el plan: el optimizador entra por `forum`, baja a
    `thread` y llega a `messages` por `id_t`, resolviendo `date_m` fila por
    fila en vez de usar `ix_messages_date_m`. Medido sobre el corpus real,
    contar un rango de un año pasaba de ~1 s a ~50 s por tener los joins
    puestos siempre.

    Tampoco se joinea `social_media`: `forum.id_sm` ya es la FK, así que
    filtrar por ahí evita una tabla más en el plan.

    `id_ss` es opcional y acota por `id_m <= snapshot.max_id_m_ss`, igual que
    hace `mensajes_para_run` para un run real. Se resuelve con una subquery
    (no con un SELECT aparte) para no pagar un roundtrip extra ni desalinear
    el número mostrado del que después ejecuta el run.

    `foros` (lista de `id_f` incluidos) es el filtro de fuentes de un run: ver
    `_filtrar_por_foros`. Se puede combinar con `id_sm`.
    """
    query = session.query(Message.id_m)

    if id_sm is not None:
        query = (
            query
            .join(Thread, Thread.id_t == Message.id_t)
            .join(Forum, Forum.id_f == Thread.id_f)
            .filter(Forum.id_sm == id_sm)
        )

    # Con `id_sm` el join a `thread` ya está puesto.
    query = _filtrar_por_foros(query, foros, unir_thread=id_sm is None)

    if id_ss is not None:
        query = query.filter(
            Message.id_m <= (
                session.query(Snapshot.max_id_m_ss)
                .filter(Snapshot.id_ss == id_ss)
                .scalar_subquery()
            )
        )

    if fecha_inicio is not None:
        # Fuerza la hora a 00:00:00
        inicio_dia = datetime.combine(fecha_inicio, time.min)
        query = query.filter(Message.date_m >= inicio_dia)

    if fecha_fin is not None:
        # Fuerza la hora a 23:59:59.999999
        fin_dia = datetime.combine(fecha_fin, time.max)
        query = query.filter(Message.date_m <= fin_dia)

    query = _filtrar_por_idioma(query, idiomas)
    query = _filtrar_por_probabilidad(query, prob_min, prob_max)

    return query


def contar_mensajes_filtrados(
    session: Session,
    fecha_inicio=None,
    fecha_fin=None,
    id_sm: int | None = None,
    id_ss: int | None = None,
    idiomas: list[str] | None = None,
    prob_min: float | None = None,
    prob_max: float | None = None,
    foros: list[int] | None = None,
):
    """
    Cantidad de mensajes que cumplen los filtros de fecha y/o red social.

    Reutiliza `_query_mensajes_filtrados` (la misma base que usa
    `muestrear_mensajes`) para que el número que ve el usuario antes de
    muestrear coincida exactamente con el universo del que después se va a
    elegir la muestra. Cuando hay filtro de red social los joins son hacia el
    lado "uno" de la relación (thread -> forum), así que no hay fan-out y
    `.count()` es seguro sin necesitar DISTINCT.
    """
    return _query_mensajes_filtrados(
        session, fecha_inicio, fecha_fin, id_sm, id_ss, idiomas, prob_min, prob_max,
        foros=foros,
    ).count()


# Cuántos IDs candidatos se sortean por cada mensaje pedido. Con el corpus
# actual (~93% de densidad en id_m) un factor de 20 llena la muestra de una
# pasada incluso con filtros que dejan afuera el 90% de las filas.


CANDIDATOS_POR_MENSAJE = 20


def _techo_de_ids(session: Session, id_ss: int | None) -> int | None:
    """Hasta qué `id_m` tiene sentido sortear.

    Sin snapshot es el máximo de la tabla. Con snapshot es el corte
    (`max_id_m_ss`), y usarlo importa: sortear contra el máximo de la tabla
    cuando el snapshot corta por la mitad tiraría la mitad de los candidatos
    fuera de rango, y la muestra se llenaría a fuerza de caer al ORDER BY
    RAND(). Se toma el mínimo de los dos por si el snapshot quedó apuntando más
    arriba que el último id que hoy existe (mensajes borrados).
    """
    max_id = session.query(func.max(Message.id_m)).scalar()
    if max_id is None:
        return None

    if id_ss is None:
        return max_id

    corte = (
        session.query(Snapshot.max_id_m_ss)
        .filter(Snapshot.id_ss == id_ss)
        .scalar()
    )
    if corte is None:
        # Snapshot inexistente: que no devuelva una muestra "del corpus entero"
        # como si el filtro no estuviera. El llamador ve una muestra vacía, que
        # es la lectura honesta de "ese corte no existe".
        return None
    return min(max_id, int(corte))


def _elegir_ids_al_azar(
    session: Session,
    fecha_inicio=None,
    fecha_fin=None,
    id_sm: int | None = None,
    cantidad: int = 50,
    id_ss: int | None = None,
    idiomas: list[str] | None = None,
    prob_min: float | None = None,
    prob_max: float | None = None,
) -> list[int]:
    """
    Elige `cantidad` id_m al azar entre los que cumplen el filtro.

    No usa ORDER BY RAND(): eso obliga a generar un número aleatorio para cada
    una de las filas candidatas y ordenarlas todas para quedarse con unas
    pocas. Sobre el corpus entero medía más de 55 s, aun trayendo solo `id_m`.

    En su lugar sortea IDs en el rango de la PK y los busca directo. Como id_m
    es autoincrement y casi denso, la mayoría existe; se piden de más para
    absorber los huecos y las filas que el filtro descarta. Esa búsqueda por
    PK tarda menos de un segundo.

    Si el filtro es tan selectivo que el sorteo no llega a llenar la muestra
    (por ejemplo un año viejo, con pocos miles de mensajes), cae al ORDER BY
    RAND() de siempre — que sobre un conjunto chico es instantáneo.

    El filtro de idioma es justamente de los selectivos: un idioma marginal deja
    afuera más del 99% de las filas, así que casi siempre va a terminar en el
    ORDER BY RAND(). No es un problema: ese camino ordena el resultado del
    filtro, y con `ix_messages_language_m` ese resultado son miles de filas, no
    millones.
    """
    techo = _techo_de_ids(session, id_ss)
    if techo is None or techo < 1:
        return []

    filtros = dict(
        fecha_inicio=fecha_inicio,
        fecha_fin=fecha_fin,
        id_sm=id_sm,
        id_ss=id_ss,
        idiomas=idiomas,
        prob_min=prob_min,
        prob_max=prob_max,
    )

    cuantos = min(cantidad * CANDIDATOS_POR_MENSAJE, techo)
    candidatos = random.sample(range(1, techo + 1), cuantos)

    ids = [
        fila[0]
        for fila in _query_mensajes_filtrados(session, **filtros)
        .filter(Message.id_m.in_(candidatos))
        .limit(cantidad)
        .all()
    ]
    if len(ids) >= cantidad:
        return ids

    return [
        fila[0]
        for fila in _query_mensajes_filtrados(session, **filtros)
        .order_by(func.rand())
        .limit(cantidad)
        .all()
    ]


def muestrear_mensajes(
    session: Session,
    fecha_inicio=None,
    fecha_fin=None,
    id_sm: int | None = None,
    cantidad: int = 50,
    id_ss: int | None = None,
    idiomas: list[str] | None = None,
    prob_min: float | None = None,
    prob_max: float | None = None,
):
    """
    Devuelve una muestra aleatoria de mensajes (con su contexto de red social,
    foro y thread) que cumplen los filtros dados. Pensada para una vista
    rápida y representativa del corpus sin tener que recorrerlo entero.

    Además de fecha y red social, la muestra se puede acotar a un `snapshot`
    (mira exactamente el mismo corte que va a ver un run), a uno o varios
    idiomas detectados y a un rango de confianza de esa detección. Esto último
    es lo que permite usar el muestreo para lo que se usa en la práctica:
    mirar con los propios ojos qué clasificó el detector en la zona dudosa
    —digamos, entre 0,5 y 0,7— antes de decidir dónde poner el umbral.

    Cada fila trae también `idioma` y `probabilidad`, aunque no se haya
    filtrado por ellos: sin eso, leer una muestra obliga a ir a buscar a mano
    qué se detectó en cada mensaje.

    Se hace en dos pasos a propósito:
    1) Se eligen los `id_m` (columna angosta, indexada) con
       `_elegir_ids_al_azar`. Si se ordenara por RAND() la query con todas las
       columnas —en particular `message_m`, que es TEXT—, MySQL/MariaDB
       necesita armar una tabla temporal en disco con el texto completo de
       cada fila candidata antes de poder ordenarla.
    2) Con los IDs ya elegidos, se trae el detalle completo (JOIN + texto)
       solo para esas filas.
    """
    ids_muestreados = _elegir_ids_al_azar(
        session, fecha_inicio, fecha_fin, id_sm, cantidad,
        id_ss, idiomas, prob_min, prob_max,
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
            Message.message_m.label("mensaje"),
            Message.language_m.label("idioma"),
            Message.language_probability_m.label("probabilidad"),
        )
        .join(Thread, Thread.id_t == Message.id_t)
        .join(Forum, Forum.id_f == Thread.id_f)
        .join(SocialMedia, SocialMedia.id_sm == Forum.id_sm)
        .filter(Message.id_m.in_(ids_muestreados))
        .all()
    )


def mapa_contexto_threads(session: Session) -> dict[int, tuple[str, str, str]]:
    """
    Precarga en memoria, en una sola consulta, el contexto de cada thread:
    `{id_t: (thread, foro, red_social)}`.

    `threads` (y sus padres `forums`/`social_media`) son órdenes de magnitud
    más chicas que `messages`. Resolver esto una única vez acá y después
    consultarlo en memoria por cada mensaje es muchísimo más barato que
    hacerle un JOIN a la tabla de mensajes completa fila por fila — que es
    justamente lo que hacía la versión anterior de la exportación.
    """
    filas = (
        session.query(Thread.id_t, Thread.name_t, Forum.name_f, SocialMedia.name_sm)
        .join(Forum, Forum.id_f == Thread.id_f)
        .join(SocialMedia, SocialMedia.id_sm == Forum.id_sm)
        .all()
    )
    return {id_t: (name_t, name_f, name_sm) for id_t, name_t, name_f, name_sm in filas}


def exportar_mensajes_filtrados(
    session: Session,
    fecha_inicio=None,
    fecha_fin=None,
    id_sm: int | None = None,
    id_ss: int | None = None,
    idiomas: list[str] | None = None,
    prob_min: float | None = None,
    prob_max: float | None = None,
    foros: list[int] | None = None,
):
    """
    Universo COMPLETO de mensajes que cumplen los filtros dados (fecha, red
    social, snapshot, idioma(s), rango de confianza y/o foros), para
    exportación a CSV.

    A diferencia de `muestrear_mensajes`, acá no interesa una muestra sino
    "todos los que matchean" — así que no hay sorteo de IDs ni `ORDER BY
    RAND()`. Se ordena por `id_m`, que ya es el orden físico de la PK y no
    cuesta nada extra.

    Ojo: esta query **no trae** `red_social`/`foro`/`thread` — a propósito.
    Con un corpus grande, resolver esos nombres con un JOIN implicaría tocar
    `threads`/`forums`/`social_media` una vez por CADA mensaje exportado. En
    cambio se devuelven solo columnas de `messages` (`id_m`, `id_t`,
    `date_m`, `message_m`); el caller debe resolver el nombre de thread/foro/
    red social por `id_t` usando `mapa_contexto_threads()`, que se calcula
    una sola vez para toda la exportación.

    El filtro por `id_sm` (red social), `idiomas` y `prob_min`/`prob_max`
    sigue funcionando igual que en el resto de los endpoints: se resuelve
    adentro de `_query_mensajes_filtrados`, contra el conjunto ya angosto de
    `id_m` candidatos, no contra el resultado final.

    Devuelve la Query sin materializar (no `.all()`): con un corpus grande el
    caller (el endpoint HTTP) debe iterarla con `.yield_per()`, e idealmente
    con `.execution_options(stream_results=True)` para que el driver de
    MySQL use un cursor server-side en lugar de bajar todo el resultset a
    memoria antes de empezar a iterar.
    """
    ids_filtrados = _query_mensajes_filtrados(
        session, fecha_inicio, fecha_fin, id_sm, id_ss, idiomas, prob_min, prob_max,
        foros=foros,
    ).subquery()

    return (
        session.query(Message.id_m, Message.id_t, Message.date_m, Message.message_m)
        .join(ids_filtrados, ids_filtrados.c.id_m == Message.id_m)
        .order_by(Message.id_m)
    )
