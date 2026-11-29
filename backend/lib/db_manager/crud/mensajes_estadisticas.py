"""Mensajes (`message`): estadísticas por año, red, foro, idioma y confianza."""

from datetime import datetime, time

from sqlalchemy import case, func, select
from sqlalchemy.orm import Session

from ..models import Forum, Message, SocialMedia, Thread
from .mensajes_lectura import IDIOMA_SIN_DETECTAR, _filtrar_por_probabilidad


def _conteo_mensajes_por_thread(fecha_inicio=None, fecha_fin=None):
    """
    Subquery: cantidad de mensajes por thread, agrupando ANTES de tocar
    threads/forums/social_media.

    Esta es la optimización clave para las estadísticas por foro/red social:
    en vez de unir la tabla completa de `messages` (la más grande, por lejos)
    contra las tablas de dimensión y recién ahí agrupar, primero se agrupa
    `messages` por `id_t` —columna angosta e indexada— sola. El resultado
    tiene una fila por thread (miles, no millones), así que el join contra
    threads/forums que viene después es liviano: se está uniendo una tabla
    chica con otra tabla chica, nunca con `messages` entera.
    """
    query = select(Message.id_t, func.count(Message.id_m).label("cnt")).group_by(Message.id_t)
    if fecha_inicio is not None:
        # Fuerza la hora a 00:00:00
        inicio_dia = datetime.combine(fecha_inicio, time.min)
        query = query.filter(Message.date_m >= inicio_dia)

    if fecha_fin is not None:
        # Fuerza la hora a 23:59:59.999999
        fin_dia = datetime.combine(fecha_fin, time.max)
        query = query.filter(Message.date_m <= fin_dia)

    return query.subquery()


def _conteo_mensajes_por_thread_y_anio(fecha_inicio=None, fecha_fin=None):
    """
    Igual que `_conteo_mensajes_por_thread`, pero agrupando también por año.
    Sigue habiendo una sola pasada por `messages`, con muchas menos filas de
    salida que mensajes (una por combinación thread/año), lo que mantiene
    liviano el join contra threads/forums que se hace después para filtrar
    por red social.
    """
    anio = func.year(Message.date_m).label("anio")
    query = select(Message.id_t, anio, func.count(Message.id_m).label("cnt")).group_by(
        Message.id_t, anio
    )
    if fecha_inicio is not None:
        # Fuerza la hora a 00:00:00
        inicio_dia = datetime.combine(fecha_inicio, time.min)
        query = query.filter(Message.date_m >= inicio_dia)

    if fecha_fin is not None:
        # Fuerza la hora a 23:59:59.999999
        fin_dia = datetime.combine(fecha_fin, time.max)
        query = query.filter(Message.date_m <= fin_dia)

    return query.subquery()


def estadisticas_mensajes_por_anio(session: Session, id_sm: int | None = None, fecha_inicio=None, fecha_fin=None):
    """
    Cantidad de mensajes agrupados por año, opcionalmente filtrados por red
    social y/o una franja de fechas. Pensado para alimentar un gráfico
    (torta, barras) de la distribución temporal del corpus.
    """
    if id_sm is None:
        # Sin filtro de red social no hace falta tocar threads/forums: se
        # agrupa `messages` directo por año, en una sola pasada sobre la
        # tabla grande. El filtro de fecha va en el WHERE de esa misma
        # pasada, no cambia el plan.
        anio = func.year(Message.date_m).label("anio")
        query = session.query(anio, func.count(Message.id_m).label("cantidad"))
        if fecha_inicio is not None:
            # Fuerza la hora a 00:00:00
            inicio_dia = datetime.combine(fecha_inicio, time.min)
            query = query.filter(Message.date_m >= inicio_dia)
        if fecha_fin is not None:
            # Fuerza la hora a 23:59:59.999999
            fin_dia = datetime.combine(fecha_fin, time.max)
            query = query.filter(Message.date_m <= fin_dia)
        return query.group_by(anio).order_by(anio).all()

    # Con filtro de red social: se pre-agrega por (thread, año) —aplicando
    # ahí mismo el filtro de fecha— y el join contra threads/forums para
    # filtrar por id_sm ocurre sobre ese resultado ya reducido, no sobre
    # `messages` fila por fila.
    conteo_sq = _conteo_mensajes_por_thread_y_anio(fecha_inicio, fecha_fin)
    return (
        session.query(
            conteo_sq.c.anio.label("anio"),
            func.sum(conteo_sq.c.cnt).label("cantidad"),
        )
        .select_from(conteo_sq)
        .join(Thread, Thread.id_t == conteo_sq.c.id_t)
        .join(Forum, Forum.id_f == Thread.id_f)
        .filter(Forum.id_sm == id_sm)
        .group_by(conteo_sq.c.anio)
        .order_by(conteo_sq.c.anio)
        .all()
    )


def estadisticas_mensajes_por_red_social(session: Session, fecha_inicio=None, fecha_fin=None):
    """
    Cantidad de mensajes por red social, opcionalmente acotada a una franja de
    fechas. Complementa la estadística por año para armar, por ejemplo, un
    gráfico de torta de participación por red.

    Se apoya en `_conteo_mensajes_por_thread`: el filtro de fecha se aplica
    dentro de esa subquery (sobre `messages`, con su propio índice), y el
    join hacia forum/social_media se hace sobre el resultado ya agrupado por
    thread, no sobre cada mensaje.
    """
    conteo_sq = _conteo_mensajes_por_thread(fecha_inicio, fecha_fin)
    return (
        session.query(
            SocialMedia.name_sm.label("red_social"),
            func.sum(conteo_sq.c.cnt).label("cantidad"),
        )
        .select_from(SocialMedia)
        .join(Forum, Forum.id_sm == SocialMedia.id_sm)
        .join(Thread, Thread.id_f == Forum.id_f)
        .join(conteo_sq, conteo_sq.c.id_t == Thread.id_t)
        .group_by(SocialMedia.name_sm)
        .order_by(func.sum(conteo_sq.c.cnt).desc())
        .all()
    )


def estadisticas_mensajes_por_foro(
    session: Session,
    id_sm: int,
    fecha_inicio=None,
    fecha_fin=None,
):
    """
    Cantidad de mensajes por foro dentro de UNA red social puntual,
    opcionalmente acotada a una franja de fechas.

    Es el "nivel de abajo" de `estadisticas_mensajes_por_red_social`: cuando
    el usuario ya eligió una red social en el gráfico de torta, en vez de
    seguir mostrando un solo gajo (esa red social contra sí misma) tiene más
    sentido desglosar cómo se reparten sus mensajes entre sus distintos
    foros. Misma optimización: se agrupa por thread antes de tocar forum.
    """
    conteo_sq = _conteo_mensajes_por_thread(fecha_inicio, fecha_fin)
    return (
        session.query(
            Forum.name_f.label("foro"),
            func.sum(conteo_sq.c.cnt).label("cantidad"),
        )
        .select_from(Forum)
        .join(Thread, Thread.id_f == Forum.id_f)
        .join(conteo_sq, conteo_sq.c.id_t == Thread.id_t)
        .filter(Forum.id_sm == id_sm)
        .group_by(Forum.name_f)
        .order_by(func.sum(conteo_sq.c.cnt).desc())
        .all()
    )


def _codigos_de_idioma(idiomas: list[str] | None) -> list[str] | None:
    """Saca `IDIOMA_SIN_DETECTAR` de la lista que llega de la UI.

    Las estadísticas por idioma trabajan sólo sobre lo que ya tiene idioma
    detectado: "sin detectar" no es un idioma, es trabajo pendiente, y meterlo
    en un gráfico de distribución lo haría pasar por uno más. El muestreo sí lo
    acepta —ahí el objetivo es ver mensajes, incluidos los que están sin
    procesar—, por eso el filtro se limpia acá y no en `_filtrar_por_idioma`.

    Devuelve None si no había filtro, y una lista vacía si el único valor
    pedido era el centinela; el llamador distingue los dos casos (vacía =
    "pidieron algo que acá no existe" = ningún resultado).
    """
    if not idiomas:
        return None
    return [i for i in idiomas if i != IDIOMA_SIN_DETECTAR]


def _conteo_mensajes_por_thread_e_idioma(
    fecha_inicio=None,
    fecha_fin=None,
    idiomas: list[str] | None = None,
    prob_min: float | None = None,
    prob_max: float | None = None,
):
    """
    Igual que `_conteo_mensajes_por_thread`, pero agrupando también por idioma
    detectado, y arrastrando lo necesario para promediar la probabilidad más
    arriba sin volver a tocar `messages`.

    `suma_prob` y `cnt_prob` van separados a propósito: el promedio final es el
    de todos los mensajes juntos, no el promedio de los promedios por thread.
    Con la suma y la cantidad se puede reagregar bien; con un AVG por thread ya
    no —un thread de 3 mensajes pesaría lo mismo que uno de 30.000.

    `cnt_prob` cuenta sólo las probabilidades no nulas: puede haber filas con
    `language_m` puesto y `language_probability_m` en NULL si quedaron de una
    corrida vieja, y dividir por `cnt` las subestimaría.
    """
    query = (
        select(
            Message.id_t,
            Message.language_m.label("idioma"),
            func.count(Message.id_m).label("cnt"),
            func.sum(Message.language_probability_m).label("suma_prob"),
            func.count(Message.language_probability_m).label("cnt_prob"),
        )
        .filter(Message.language_m.isnot(None))
        .group_by(Message.id_t, Message.language_m)
    )
    if fecha_inicio is not None:
        # Fuerza la hora a 00:00:00
        inicio_dia = datetime.combine(fecha_inicio, time.min)
        query = query.filter(Message.date_m >= inicio_dia)

    if fecha_fin is not None:
        # Fuerza la hora a 23:59:59.999999
        fin_dia = datetime.combine(fecha_fin, time.max)
        query = query.filter(Message.date_m <= fin_dia)

    if idiomas:
        query = query.filter(Message.language_m.in_(idiomas))
    query = _filtrar_por_probabilidad(query, prob_min, prob_max)

    return query.subquery()


def estadisticas_mensajes_por_idioma(
    session: Session,
    id_sm: int | None = None,
    fecha_inicio=None,
    fecha_fin=None,
    idiomas: list[str] | None = None,
    prob_min: float | None = None,
    prob_max: float | None = None,
):
    """
    Cantidad de mensajes por idioma detectado (`language_m`), con la
    probabilidad promedio de esa detección, opcionalmente acotado a una
    red social y/o franja de fechas. Los mensajes con language_m IS NULL
    (todavía no procesados por detectLanguage.py) se excluyen: no son un
    idioma, son "sin detectar todavía".

    `idiomas` acota a un subconjunto de códigos, y `prob_min`/`prob_max` a un
    rango de confianza. Con el rango puesto, la `cantidad` de cada idioma pasa a
    ser "cuántos mensajes de ese idioma se detectaron con esta confianza", que
    es la pregunta detrás de elegir un umbral — y por eso el promedio que sale
    al lado es el del rango, no el del idioma entero.

    Devuelve filas `(idioma, cantidad, probabilidad_promedio)`, de mayor a
    menor cantidad. `probabilidad_promedio` puede venir en NULL si ninguna
    de las filas de ese idioma tiene probabilidad guardada.
    """
    codigos = _codigos_de_idioma(idiomas)
    if codigos is not None and not codigos:
        # Pidieron filtrar por "sin detectar" y nada más: acá no hay nada que
        # devolver, y no filtrar sería mostrar todo lo contrario a lo pedido.
        return []

    if id_sm is None:
        # Sin filtro de red social no hace falta tocar threads/forums: una
        # sola pasada agrupando por `language_m`, que después del índice
        # `ix_messages_language_m` —compuesto con la probabilidad— se resuelve
        # recorriendo el índice y no la tabla.
        query = session.query(
            Message.language_m.label("idioma"),
            func.count(Message.id_m).label("cantidad"),
            func.avg(Message.language_probability_m).label("probabilidad_promedio"),
        ).filter(Message.language_m.isnot(None))

        if fecha_inicio is not None:
            # Fuerza la hora a 00:00:00
            inicio_dia = datetime.combine(fecha_inicio, time.min)
            query = query.filter(Message.date_m >= inicio_dia)
        if fecha_fin is not None:
            # Fuerza la hora a 23:59:59.999999
            fin_dia = datetime.combine(fecha_fin, time.max)
            query = query.filter(Message.date_m <= fin_dia)

        if codigos:
            query = query.filter(Message.language_m.in_(codigos))
        query = _filtrar_por_probabilidad(query, prob_min, prob_max)

        return (
            query.group_by(Message.language_m)
            .order_by(func.count(Message.id_m).desc())
            .all()
        )

    # Con filtro de red social, misma optimización que las otras dos
    # estadísticas: se pre-agrega por (thread, idioma) y el join contra
    # threads/forums ocurre sobre ese resultado ya reducido.
    conteo_sq = _conteo_mensajes_por_thread_e_idioma(
        fecha_inicio, fecha_fin, codigos, prob_min, prob_max
    )
    cantidad = func.sum(conteo_sq.c.cnt)
    # NULLIF evita la división por cero cuando un idioma no tiene ninguna
    # probabilidad guardada: ahí el promedio es NULL, que es la respuesta
    # honesta ("no sabemos"), no un 0.
    promedio = func.sum(conteo_sq.c.suma_prob) / func.nullif(
        func.sum(conteo_sq.c.cnt_prob), 0
    )
    return (
        session.query(
            conteo_sq.c.idioma.label("idioma"),
            cantidad.label("cantidad"),
            promedio.label("probabilidad_promedio"),
        )
        .select_from(conteo_sq)
        .join(Thread, Thread.id_t == conteo_sq.c.id_t)
        .join(Forum, Forum.id_f == Thread.id_f)
        .filter(Forum.id_sm == id_sm)
        .group_by(conteo_sq.c.idioma)
        .order_by(cantidad.desc())
        .all()
    )


def listar_idiomas_detectados(session: Session):
    """Códigos de idioma presentes en el corpus, en orden alfabético.

    Es el catálogo para el multiselect de la UI, no una estadística: por eso
    devuelve los códigos pelados y sin contar nada. Un `SELECT DISTINCT` sobre
    `language_m` lo resuelve MariaDB saltando de valor en valor dentro de
    `ix_messages_language_m` (loose index scan): toca tantas entradas como
    idiomas distintos hay, no 12,5 M. Contar al mismo tiempo obligaría a
    recorrer el índice entero, y para llenar un desplegable no hace falta.
    """
    filas = (
        session.query(Message.language_m)
        .filter(Message.language_m.isnot(None))
        .distinct()
        .order_by(Message.language_m)
        .all()
    )
    return [fila[0] for fila in filas]


# Tramos en los que se parte el 0.0-1.0 para el histograma de confianza. Diez da
# cortes en los múltiplos de 0,1, que es como se habla del umbral ("de 0,7 para
# arriba") y evita tener que explicar el ancho del tramo.
BINS_PROBABILIDAD = 10

# Tramo aparte para las filas con idioma pero sin confianza guardada. Va como
# -1 y no como 0 porque no es "confianza cero": son filas de una corrida vieja
# que no guardaba la probabilidad, y mezclarlas con el primer tramo inventaría
# detecciones malas que nunca existieron.
TRAMO_SIN_PROBABILIDAD = -1


def _tramo_probabilidad(bins: int):
    """Expresión SQL que ubica cada mensaje en su tramo de confianza.

    La rama del 1.0 no es un detalle: `FLOOR(1.0 * 10)` da 10, o sea un tramo
    extra con un único valor adentro —y justo el valor más frecuente, porque una
    detección perfecta es de lo más común—. Va como CASE y no como
    `LEAST(..., bins - 1)`, que sería más corto, porque SQLite no tiene LEAST y
    estos modelos también se usan contra SQLite en las pruebas.
    """
    return case(
        (Message.language_probability_m.is_(None), TRAMO_SIN_PROBABILIDAD),
        (Message.language_probability_m >= 1.0, bins - 1),
        else_=func.floor(Message.language_probability_m * bins),
    )


def distribucion_probabilidad_idioma(
    session: Session,
    id_sm: int | None = None,
    fecha_inicio=None,
    fecha_fin=None,
    idiomas: list[str] | None = None,
    prob_min: float | None = None,
    prob_max: float | None = None,
    bins: int = BINS_PROBABILIDAD,
):
    """
    Cuántos mensajes cayeron en cada tramo de confianza de la detección.

    Es la vista que el promedio por idioma no da: dos idiomas con promedio 0,85
    pueden ser uno con todo el volumen apretado ahí y otro mitad en 0,99 y mitad
    en 0,6. Para decidir a partir de qué probabilidad se confía en la detección
    hace falta ver el reparto, no el centro.

    Devuelve filas `(tramo, cantidad)` ordenadas por tramo, donde `tramo` es el
    índice entero del bin —0 es [0,0 - 0,1), `bins - 1` es [0,9 - 1,0]— y
    `TRAMO_SIN_PROBABILIDAD` agrupa a los que tienen idioma pero no confianza.
    Traducir el índice a una etiqueta legible es tarea de quien muestra.

    Se agrupa por un tramo calculado y no por la probabilidad cruda a propósito:
    es un float, así que agrupar por su valor daría miles de grupos de una fila
    cada uno.
    """
    codigos = _codigos_de_idioma(idiomas)
    if codigos is not None and not codigos:
        return []

    tramo = _tramo_probabilidad(bins).label("tramo")

    if id_sm is None:
        # Mismo criterio que el resto de las estadísticas: sin filtro de red
        # social no se joinea nada, así el agrupado se resuelve en una sola
        # pasada por `ix_messages_language_fecha`.
        query = session.query(
            tramo, func.count(Message.id_m).label("cantidad")
        ).filter(Message.language_m.isnot(None))

        if fecha_inicio is not None:
            # Fuerza la hora a 00:00:00
            inicio_dia = datetime.combine(fecha_inicio, time.min)
            query = query.filter(Message.date_m >= inicio_dia)
        if fecha_fin is not None:
            # Fuerza la hora a 23:59:59.999999
            fin_dia = datetime.combine(fecha_fin, time.max)
            query = query.filter(Message.date_m <= fin_dia)

        if codigos:
            query = query.filter(Message.language_m.in_(codigos))
        query = _filtrar_por_probabilidad(query, prob_min, prob_max)

        return query.group_by(tramo).order_by(tramo).all()

    # Con red social: se pre-agrega por (thread, tramo) —una fila por
    # combinación, no por mensaje— y recién después se joinea contra
    # threads/forums, que es lo que evita unir `messages` entera.
    sub = (
        select(
            Message.id_t,
            tramo,
            func.count(Message.id_m).label("cnt"),
        )
        .filter(Message.language_m.isnot(None))
        .group_by(Message.id_t, tramo)
    )
    if fecha_inicio is not None:
        inicio_dia = datetime.combine(fecha_inicio, time.min)
        sub = sub.filter(Message.date_m >= inicio_dia)
    if fecha_fin is not None:
        fin_dia = datetime.combine(fecha_fin, time.max)
        sub = sub.filter(Message.date_m <= fin_dia)
    if codigos:
        sub = sub.filter(Message.language_m.in_(codigos))
    sub = _filtrar_por_probabilidad(sub, prob_min, prob_max).subquery()

    cantidad = func.sum(sub.c.cnt)
    return (
        session.query(sub.c.tramo.label("tramo"), cantidad.label("cantidad"))
        .select_from(sub)
        .join(Thread, Thread.id_t == sub.c.id_t)
        .join(Forum, Forum.id_f == Thread.id_f)
        .filter(Forum.id_sm == id_sm)
        .group_by(sub.c.tramo)
        .order_by(sub.c.tramo)
        .all()
    )
