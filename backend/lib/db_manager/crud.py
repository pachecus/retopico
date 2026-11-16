"""
Funciones de acceso a datos (capa "CRUD").

Estas son las funciones que, más adelante, los endpoints de la API van
a llamar. Por ahora se pueden probar directo desde una consola Python
o un script, sin necesidad de tener el servidor HTTP corriendo.

Convención: cada función recibe una `session` ya abierta (no la crea
ni la cierra ella misma) para que quien la llama controle el ciclo de
vida de la transacción (commit/rollback) según el caso de uso.

Organización del archivo: las funciones están agrupadas por la tabla
(objeto) que afectan principalmente, en el orden en que aparecen en el
modelo de datos. Dentro de cada tabla van primero las de lectura
(listar/obtener/buscar/contar), después las de creación, después las
de modificación y por último las de borrado. Los helpers privados
(prefijo `_`) se ubican justo antes de la primera función pública que
los usa.

Nota de arquitectura: las funciones de orquestación (reset de
schedules, cola de runs, diagnóstico) viven acá y no en `orchestrators/`
porque nadie toca MariaDB salvo `db_manager`. Constantes como la hora
de reset o el máximo de ejecución llegan como parámetro, y sus valores
por defecto viven acá y no en el orquestador: la API también los
necesita para validar, y no puede importar un orquestador.
"""

import os
import random
import re
from bisect import bisect_right
from collections import Counter
from datetime import date, datetime, time, timedelta
from typing import NamedTuple

from sqlalchemy import case, cast, func, insert, or_, select, text, update
from sqlalchemy.dialects.mysql import DOUBLE as MYSQL_DOUBLE
from sqlalchemy.dialects.mysql import insert as mysql_insert
from sqlalchemy.orm import Session, defer, joinedload

from .models import (
    Config, SocialMedia, Forum, Thread, Message, DynamicTopic,
    MessageVersion, MessageTopic, ThreadTopic, Schedule, Preprocessing,
    PipelineSequence, PreprocessingPipeline, Snapshot, Run, Model,
    ModelInstance, Evaluation, EvaluationMethod, User, ImportedRun,
)


# ============================================================
# TRANSFERENCIA DEL CORPUS
# ============================================================

# Lo que necesita `corpus_io` para mover el corpus entre bases. Vive acá y no
# allá porque es escritura sobre MariaDB, que es de esta capa.


def upsert_filas(session: Session, modelo, filas: list[dict]) -> int:
    """Inserta o actualiza filas por clave primaria. No hace commit.

    `INSERT ... ON DUPLICATE KEY UPDATE` y no `merge()` por fila: son cientos de
    miles de filas, y de paso es **idempotente** — reimportar el mismo archivo
    dos veces no cambia nada.

    Nunca borra: una fila que no viene en el archivo se queda como está. Es a
    propósito (ver `corpus_io.md`), no un descuido.
    """
    if not filas:
        return 0

    tabla = modelo.__table__
    claves = {c.name for c in tabla.primary_key.columns}
    columnas = [c for c in filas[0] if c not in claves]

    stmt = mysql_insert(tabla).values(filas)
    session.execute(stmt.on_duplicate_key_update(
        **{c: stmt.inserted[c] for c in columnas}))
    return len(filas)


def mensajes_hasta(session: Session, hasta_id: int, desde_id: int = 0,
                   limite: int = 50_000):
    """Mensajes del tramo `(desde_id, hasta_id]`, por id creciente y de a lotes.

    El corte por `id_m` y no por fecha coincide con el de un snapshot: orden de
    inserción.

    `language_probability_m` se lee casteada a DOUBLE: es FLOAT en la base, y
    MySQL la trunca a 6 dígitos en el protocolo de texto — sin el cast, una fila
    puede cruzar el umbral del filtro de idioma al copiarse. Detalle completo en
    `corpus_io.md`. Por lo mismo se piden columnas y no entidades: sobre una
    entidad el atributo ya viene truncado.
    """
    columnas = [
        # asdecimal=False: se quiere el float, no un Decimal de diez dígitos.
        cast(c, MYSQL_DOUBLE(asdecimal=False)).label(c.name)
        if c.name == "language_probability_m" else c
        for c in Message.__table__.columns
    ]
    return (
        session.query(*columnas)
        .filter(Message.id_m > desde_id, Message.id_m <= hasta_id)
        .order_by(Message.id_m)
        .limit(limite)
        .all()
    )


def snapshots_hasta(session: Session, hasta_id: int):
    """Snapshots cuyo corte entra en lo que se está exportando.

    Uno con `max_id_m_ss` más alto que el tramo exportado sería una promesa que
    el archivo no puede cumplir: del otro lado se vería un snapshot al que le
    faltan mensajes, que es exactamente el modo de falla que hay que evitar.
    """
    return (
        session.query(Snapshot)
        .filter(Snapshot.max_id_m_ss <= hasta_id)
        .order_by(Snapshot.id_ss)
        .all()
    )


def verificar_snapshot(session: Session, id_ss: int) -> tuple[int, int] | None:
    """`(esperados, presentes)` para un snapshot, o None si no existe.

    `msg_qtty_ss` es el conteo que había al congelar el corte. Contar de nuevo
    las filas por debajo de `max_id_m_ss` y comparar es una verificación exacta
    de que el corpus llegó completo — y no hubo que inventar ningún checksum,
    ya estaba en el esquema.
    """
    fila = session.get(Snapshot, id_ss)
    if fila is None:
        return None
    presentes = (
        session.query(func.count(Message.id_m))
        .filter(Message.id_m <= fila.max_id_m_ss)
        .scalar()
    )
    return int(fila.msg_qtty_ss or 0), int(presentes)


# ============================================================
# SOCIAL MEDIA
# ============================================================

# --- Lectura ---

def listar_social_media(session: Session):
    """Todas las redes sociales, retiradas incluidas: sus mensajes siguen siendo
    corpus. Quien necesite sólo las activas filtra por `enabled_sm`, que viaja
    en la fila.
    """
    return session.query(SocialMedia).order_by(SocialMedia.id_sm).all()


def cambiar_estado_social_media(session: Session, id_sm: int, enabled_sm: bool):
    """Retira una red o la vuelve a poner en recolección. No hace commit.

    No toca los schedules: el filtro de `proximo_schedule` alcanza para que no
    corran, y pausarlos acá sería una escritura que al reactivar nadie deshace.
    """
    fila = session.get(SocialMedia, id_sm)
    if fila is None:
        raise LookupError(f"No existe la red social {id_sm}")
    fila.enabled_sm = enabled_sm
    session.flush()
    return fila


# ============================================================
# FORUM
# ============================================================

# --- Lectura ---

def listar_foros(session: Session):
    """
    Foros con su red social y cantidad de threads.
    Equivalente al JOIN + COUNT que tenías en op_ver_foros().
    """
    return (
        session.query(
            Forum.id_f,
            SocialMedia.name_sm.label("red_social"),
            Forum.name_f.label("foro"),
            func.count(Thread.id_t).label("threads"),
            Forum.last_update_f.label("ultima_actualizacion"),
        )
        .join(SocialMedia, SocialMedia.id_sm == Forum.id_sm)
        .outerjoin(Thread, Thread.id_f == Forum.id_f)
        .group_by(Forum.id_f, SocialMedia.name_sm, Forum.name_f, Forum.last_update_f)
        .order_by(Forum.id_f)
        .all()
    )


def foros_con_estado(session: Session, id_sm: int | None = None) -> list[dict]:
    """Los foros con su estado frente al año en curso.

    Cuenta hilos y no mensajes a propósito: contar mensajes obliga a agregar
    sobre toda la tabla agrupando por foro, y eso son veinte segundos contra un
    frontend que corta a los diez.
    """
    corte = ventana_cambiada_en(session)
    q = (
        session.query(
            Forum.id_f, Forum.id_sm, Forum.name_f, Forum.external_id_f,
            Forum.last_update_f, SocialMedia.name_sm, SocialMedia.enabled_sm,
            func.count(Thread.id_t).label("hilos"),
        )
        .join(SocialMedia, SocialMedia.id_sm == Forum.id_sm)
        .outerjoin(Thread, Thread.id_f == Forum.id_f)
        .group_by(Forum.id_f)
        .order_by(SocialMedia.name_sm, Forum.name_f)
    )
    if id_sm is not None:
        q = q.filter(Forum.id_sm == id_sm)

    return [{
        "id_f": f.id_f,
        "id_sm": f.id_sm,
        "red": f.name_sm,
        "nombre": f.name_f,
        "external_id_f": f.external_id_f,
        "hilos": f.hilos,
        "last_update_f": f.last_update_f,
        "red_activa": bool(f.enabled_sm),
        # Cuatro estados que conviene no confundir. `red_retirada` va primero
        # porque explica el resto: un foro de una red parada puede estar
        # pendiente para siempre y no es un problema a resolver.
        "estado": (
            "red_retirada" if not f.enabled_sm
            else "sin_identificador" if not f.external_id_f
            else "cubierto" if f.last_update_f and f.last_update_f >= corte
            else "pendiente"
        ),
    } for f in q.all()]


def foros_a_recorrer(session: Session, id_sm: int) -> list[Forum]:
    """Los foros de una red, en el orden en que conviene recorrerlos.

    Primero los que nunca completaron una pasada limpia, **del más chico al más
    grande**; después los ya cubiertos, del que hace más que no se revisa.

    El desempate por volumen es lo que evita que un canal enorme acapare todas
    las corridas. Un canal con millones de comentarios no entra en una franja de
    dos horas, así que nunca completa, así que su marca sigue en NULL y vuelve a
    ir primero al día siguiente: los demás no reciben nada durante semanas. Yendo
    de menor a mayor, los chicos cierran en una o dos noches y el grande avanza
    con lo que sobra.

    El volumen es el que ya está bajado, no el real de la fuente. Sirve igual
    porque se autoajusta: un foro poco recolectado va primero, y a medida que se
    llena baja en la lista.
    """
    foros = session.query(Forum).filter(Forum.id_sm == id_sm).all()

    volumen = dict(
        session.query(Forum.id_f, func.count(Message.id_m))
        .outerjoin(Thread, Thread.id_f == Forum.id_f)
        .outerjoin(Message, Message.id_t == Thread.id_t)
        .filter(Forum.id_sm == id_sm)
        .group_by(Forum.id_f)
        .all()
    )

    return sorted(foros, key=lambda f: (
        f.last_update_f is not None,                              # pendientes primero
        volumen.get(f.id_f, 0) if f.last_update_f is None else 0,  # entre ellos, el más chico
        f.last_update_f or datetime.min,                           # entre los cubiertos, el más viejo
    ))


def cobertura_de_la_ventana(session: Session, id_sm: int | None = None) -> dict:
    """Cuántos foros completaron una pasada limpia sobre el año en curso.

    En cero pendientes, el año está cubierto: es el momento de congelar un
    snapshot y avanzar al siguiente.

    **Los foros sin identificador quedan fuera de la cuenta.** El recolector los
    saltea, así que nunca pueden quedar cubiertos: incluirlos dejaría
    `pendientes` clavado por encima de cero para siempre, y la señal de "el año
    cerró" no se encendería nunca. Se siguen viendo en `foros_con_estado`, que
    es donde hay que ir a arreglarlos.

    **Los de una red retirada, igual.** Sin este filtro, retirar una red
    trabaría el avance de año para siempre: el botón se deshabilita con
    `pendientes > 0`. Con `id_sm` explícito se cuentan igual, porque ahí quien
    pregunta ya sabe por qué red pregunta.
    """
    corte = ventana_cambiada_en(session)
    q = (
        session.query(Forum)
        .join(SocialMedia, SocialMedia.id_sm == Forum.id_sm)
        .filter(Forum.external_id_f.isnot(None))
    )
    if id_sm is not None:
        q = q.filter(Forum.id_sm == id_sm)
    else:
        q = q.filter(SocialMedia.enabled_sm.is_(True))

    total = q.count()
    al_dia = q.filter(Forum.last_update_f.isnot(None),
                      Forum.last_update_f >= corte).count()
    return {"total": total, "cubiertos": al_dia, "pendientes": total - al_dia}

# --- Creación ---

def crear_foro(session: Session, id_sm: int, external_id_f: str,
               name_f: str | None = None) -> Forum:
    """Alta de un canal, subreddit o foro. El recolector lo toma en su próxima corrida.

    `name_f` es provisorio: el recolector lo reemplaza por el que devuelva la fuente
    la primera vez que lo resuelva.
    """
    nuevo = Forum(id_sm=id_sm, external_id_f=external_id_f,
                  name_f=name_f or external_id_f, last_update_f=None)
    session.add(nuevo)
    session.flush()
    return nuevo

# --- Modificación ---

def renombrar_foro(session: Session, id_f: int, nombre: str) -> None:
    """El nombre visible lo controla la fuente y puede cambiar; lo que identifica
    la fila es `external_id_f`."""
    (
        session.query(Forum)
        .filter(Forum.id_f == id_f)
        .update({Forum.name_f: nombre}, synchronize_session=False)
    )


def actualizar_identificador(session: Session, id_f: int, external_id_f: str) -> None:
    """Cambia con qué se le pregunta a la fuente por este foro."""
    if session.get(Forum, id_f) is None:
        raise LookupError(f"No existe el foro {id_f}")
    (
        session.query(Forum)
        .filter(Forum.id_f == id_f)
        .update({Forum.external_id_f: external_id_f}, synchronize_session=False)
    )


def marcar_foro_completo(session: Session, id_f: int, momento: datetime) -> None:
    """Sólo si se recorrió entero y ningún hilo quedó a medias."""
    (
        session.query(Forum)
        .filter(Forum.id_f == id_f)
        .update({Forum.last_update_f: momento}, synchronize_session=False)
    )

# --- Borrado ---

def borrar_foro(session: Session, id_f: int) -> None:
    """Baja de un foro. **Sólo si no tiene nada bajado.**

    Con hilos adentro no se borra: arrastraría mensajes que son corpus. Sacar un
    foro conservando lo que aportó es otra cosa y todavía no está resuelta.
    """
    fila = session.get(Forum, id_f)
    if fila is None:
        raise LookupError(f"No existe el foro {id_f}")

    hilos = session.query(func.count(Thread.id_t)).filter(Thread.id_f == id_f).scalar()
    if hilos:
        raise ValueError(
            f"El foro tiene {hilos} hilo(s) con datos. Borrarlo se llevaría "
            f"mensajes del corpus."
        )
    session.delete(fila)


# ============================================================
# THREAD
# ============================================================

# --- Lectura ---

def listar_threads_de_foro(session: Session, id_f: int):
    """
    Threads de un foro puntual, con cantidad de mensajes y rango de fechas.
    Equivalente a la segunda query de op_ver_threads().
    """
    return (
        session.query(
            Thread.id_t,
            Thread.name_t.label("thread"),
            func.count(Message.id_m).label("mensajes"),
            func.min(Message.date_m).label("primer_mensaje"),
            func.max(Message.date_m).label("ultimo_mensaje"),
            Thread.last_update_t.label("ultima_actualizacion"),
        )
        .outerjoin(Message, Message.id_t == Thread.id_t)
        .filter(Thread.id_f == id_f)
        .group_by(Thread.id_t, Thread.name_t, Thread.last_update_t)
        .order_by(func.max(Message.date_m).desc())
        .all()
    )


def hilos_del_foro(session: Session, id_f: int) -> dict[str, tuple]:
    """`{external_id_t: (id_t, last_update_t, external_rev_t)}` de un foro.

    Una consulta por foro y no una por hilo: el recolector decide en memoria
    cuáles saltear, y son miles.
    """
    filas = (
        session.query(Thread.external_id_t, Thread.id_t,
                      Thread.last_update_t, Thread.external_rev_t)
        .filter(Thread.id_f == id_f, Thread.external_id_t.isnot(None))
        .all()
    )
    return {f.external_id_t: (f.id_t, f.last_update_t, f.external_rev_t) for f in filas}


def _hilos_a_refrescar(session: Session, id_sm: int, antes_de: datetime):
    """Hilos de la red con mensajes guardados cuya última lectura completa es
    anterior a `antes_de`, o que no tienen ninguna."""
    con_mensajes = (
        select(Message.id_m).where(Message.id_t == Thread.id_t).exists()
    )
    return (
        session.query(Thread)
        .join(Forum, Forum.id_f == Thread.id_f)
        .filter(Forum.id_sm == id_sm,
                Thread.external_id_t.isnot(None),
                or_(Thread.last_update_t.is_(None),
                    Thread.last_update_t < antes_de),
                con_mensajes)
    )


def hilos_a_refrescar(session: Session, id_sm: int,
                      antes_de: datetime) -> list[tuple]:
    """`[(id_t, external_id_t, name_t, external_rev_t)]` para releer, del que
    hace más que no se lee al más reciente; los que no tienen marca, primero.

    Un hilo sin mensajes no entra: no hay nada guardado que refrescar, y si
    tiene algo nuevo lo trae la recolección.
    """
    return [
        (h.id_t, h.external_id_t, h.name_t, h.external_rev_t)
        for h in (_hilos_a_refrescar(session, id_sm, antes_de)
                  .order_by(Thread.last_update_t.isnot(None),
                            Thread.last_update_t, Thread.id_t)
                  .all())
    ]


def contar_hilos_a_refrescar(session: Session, id_sm: int,
                             antes_de: datetime) -> int:
    """Lo mismo que `hilos_a_refrescar`, contado."""
    return _hilos_a_refrescar(session, id_sm, antes_de).count()


def rango_recolectado(session: Session, id_sm: int) -> tuple[datetime, datetime]:
    """`[inicio, fin)` en UTC de los años que la red ya tiene recolectados.

    Va del inicio de `anio_inicio_corpus` al fin del año más alto entre la
    ventana actual y el mensaje más nuevo guardado de la red. No depende de
    dónde esté parada la ventana: si se la vuelve a un año anterior, lo ya
    recolectado de los años siguientes sigue adentro.
    """
    piso = int(_valor_config(session, "anio_inicio_corpus"))
    _, fin_ventana = ventana_del_corpus(session)
    mas_nuevo = (
        session.query(func.max(Message.date_m))
        .join(Thread, Thread.id_t == Message.id_t)
        .join(Forum, Forum.id_f == Thread.id_f)
        .filter(Forum.id_sm == id_sm)
        .scalar()
    )
    fin = fin_ventana
    if mas_nuevo is not None:
        # `date_m` es UTC: el año uruguayo del mensaje es el de UTC menos 3 h.
        anio = (mas_nuevo - _OFFSET_UY).year
        fin = max(fin, datetime(anio + 1, 1, 1) + _OFFSET_UY)
    return datetime(piso, 1, 1) + _OFFSET_UY, fin

# --- Creación ---

def crear_thread(session: Session, id_f: int, name_t: str, last_update_t):
    """Crea un thread nuevo dentro de un foro existente."""
    nuevo = Thread(id_f=id_f, name_t=name_t, last_update_t=last_update_t)
    session.add(nuevo)
    session.flush()
    return nuevo


def crear_hilo(session: Session, id_f: int, external_id_t: str,
               name_t: str, date_t: datetime | None = None) -> int:
    """Crea un hilo sin marcar, o sea pendiente de recorrer. Devuelve su `id_t`."""
    nuevo = Thread(id_f=id_f, external_id_t=external_id_t, name_t=name_t,
                   date_t=date_t, last_update_t=None, external_rev_t=None)
    session.add(nuevo)
    session.flush()
    return nuevo.id_t

# --- Modificación ---

# Usadas por lib/collectors para marcar avance. Ninguna commitea acá: el
# recolector agrupa el avance de la marca junto con sus mensajes en la
# misma transacción, porque si la marca avanza sin los mensajes esos
# mensajes no se recuperan nunca.


def marcar_hilo_completo(session: Session, id_t: int, momento: datetime,
                         revision: str | None) -> None:
    """El hilo se recorrió hasta el final. Guarda la señal con la que se saltea
    la próxima vez. Va en el mismo commit que sus mensajes.
    """
    (
        session.query(Thread)
        .filter(Thread.id_t == id_t)
        .update({Thread.last_update_t: momento, Thread.external_rev_t: revision},
                synchronize_session=False)
    )


def marcar_hilo_incompleto(session: Session, id_t: int) -> None:
    """El recorrido se cortó a mitad de este hilo.

    Borra la marca aunque el hilo estuviera completo de antes: si quedara
    puesta, se saltearía mientras su señal no se mueva y lo que falta no se
    bajaría nunca. La señal vieja se deja adrede, así deja de coincidir con la
    de la fuente y el hilo vuelve a entrar aunque nadie publique nada.
    """
    (
        session.query(Thread)
        .filter(Thread.id_t == id_t)
        .update({Thread.last_update_t: None}, synchronize_session=False)
    )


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


# --- Creación ---

def crear_mensaje(session: Session, id_t: int, message_m: str, date_m):
    """
    Inserta un mensaje nuevo en un thread existente.
    No hace commit: quien llama decide cuándo confirmar la transacción,
    para poder agrupar varias escrituras en una sola operación atómica.

    Solo guarda el texto original: la versión limpia se genera después, en
    `message_versions`, atada a una versión de stop words.
    """
    nuevo = Message(
        id_t=id_t,
        message_m=message_m,
        date_m=date_m,
    )
    session.add(nuevo)
    session.flush()  # para que nuevo.id_m quede disponible sin necesidad de commit
    return nuevo


# Una imagen incrustada en el texto: `image/png;base64,<datos>`, con o sin el
# `data:` o el host que el parser de GameOver le antepone.
#
# GameOver parte los datos con espacios en lugares al azar, pero nunca con saltos
# de línea: la imagen termina en el primero. Esos espacios sólo se aceptan si la
# imagen termina en un salto de línea (o si es enorme y llega al final del
# mensaje). Sin esa condición, una imagen seguida de texto en la misma línea se
# comería el texto, que es peor que dejar un resto de la imagen. Todo lo demás
# (Reddit, sin espacios) se saca como un bloque compacto.
_BASE64 = "A-Za-z0-9+/="
_IMAGEN_INCRUSTADA = re.compile(
    r"(?:https?://[^\s/]+/|data:)?image/[A-Za-z0-9.+-]+;base64,(?:"
    rf"[{_BASE64} ]*[{_BASE64}](?=\n)"          # partida con espacios, termina en salto
    rf"|[{_BASE64} ]{{1000,}}[{_BASE64}]\Z"     # partida y enorme, llega al final
    rf"|[{_BASE64}]+"                            # compacta
    r")"
)
MARCADOR_IMAGEN = "[imagen]"

# `message_m` es TEXT: el tope son 65.535 **bytes**, no caracteres.
MAX_BYTES_MENSAJE = 65_535
_SUFIJO_RECORTE = "[recortado]"


def limpiar_mensaje(texto: str) -> tuple[str, bool, bool]:
    """`(texto, sacó imágenes, se recortó)`.

    Cambia cada imagen incrustada por `[imagen]`: no es texto, y una sola de un
    post de 69.000 caracteres tumbó una corrida entera al no entrar en la columna.
    Si igual se pasa del tope, se recorta: el recorte es una red de seguridad
    para que un mensaje no vuelva a matar una recolección, no un criterio de limpieza.
    """
    con_imagen = False
    if ";base64," in texto:  # chequeo barato: esto corre con cada mensaje que se relee
        texto, n = _IMAGEN_INCRUSTADA.subn(MARCADOR_IMAGEN, texto)
        con_imagen = n > 0

    recortado = False
    # Con 4 bytes por carácter en el peor caso, debajo de este largo no puede pasarse.
    if len(texto) > MAX_BYTES_MENSAJE // 4 and len(texto.encode("utf-8")) > MAX_BYTES_MENSAJE:
        tope = MAX_BYTES_MENSAJE - len(_SUFIJO_RECORTE.encode("utf-8"))
        texto = texto.encode("utf-8")[:tope].decode("utf-8", errors="ignore") + _SUFIJO_RECORTE
        recortado = True
    return texto, con_imagen, recortado


def _idioma_de(texto: str, detector) -> dict:
    """Las columnas de idioma para una fila nueva, o nada si no hay detector.

    Devuelve un dict y no una tupla para poder desarmarlo en el mismo literal de
    la fila: sin detector no agrega claves y el INSERT queda exactamente como
    antes, con `language_m` librado a su default (NULL).
    """
    if detector is None:
        return {}
    idioma, probabilidad = detector(texto)
    return {"language_m": idioma, "language_probability_m": probabilidad}


def _entrantes(mensajes: list[tuple[str, datetime]],
               ventana: tuple[datetime, datetime]) -> tuple[Counter, dict]:
    """`(conteo por (texto, fecha), marcas)` de lo que trae la fuente.

    Lo que queda fuera de la ventana o vacío después de limpiar no cuenta. Las
    marcas son `(sacó imágenes, se recortó)` por clave, para los contadores.
    """
    inicio, fin = ventana
    entrantes: Counter = Counter()
    marcas: dict = {}
    for texto, fecha in mensajes:
        if not (inicio <= fecha < fin):
            continue
        limpio, con_imagen, recortado = limpiar_mensaje(texto)
        if limpio.strip():
            entrantes[(limpio, fecha)] += 1
            marcas[(limpio, fecha)] = (con_imagen, recortado)
    return entrantes, marcas


def insertar_mensajes(session: Session, id_t: int,
                      mensajes: list[tuple[str, datetime]],
                      existentes: Counter,
                      ventana: tuple[datetime, datetime],
                      idioma_de=None,
                      contadores: dict | None = None) -> int:
    """Inserta lo que falte para que la base tenga lo mismo que la fuente.

    Compara cantidades, no presencia: si la fuente trae siete copias de un texto
    y hay seis guardadas, entra una. Así se conservan los mensajes distintos que
    coinciden en texto y segundo, y a la vez releer el hilo entero no duplica
    nada.

    Se insertan filas nuevas en vez de reemplazar las viejas a propósito. Borrar
    y reinsertar daría `id_m` nuevos, y de eso cuelgan tres cosas: la FK de
    `message_versions` lo impediría, las asignaciones de tópicos quedarían
    huérfanas, y los snapshots —que cortan por orden de inserción— perderían
    retroactivamente mensajes que ya contenían.

    El filtro de la ventana se aplica acá y no en cada recolector: es *la* regla
    que define el corpus.

    `idioma_de` es `texto -> (idioma, probabilidad)`, inyectada y no importada:
    el detector vive en `lib.collectors`, que ya importa `crud`, así que el import
    al revés sería un ciclo. Se detecta sólo sobre lo que se inserta, después de
    restar lo que ya está; sin detector, o si no resuelve, `language_m` queda en
    NULL.

    Los textos se limpian (`limpiar_mensaje`) **antes** de compararlos con
    `existentes`: lo guardado ya está limpio, y comparar el texto crudo haría creer
    que falta cada mensaje con imagen y lo duplicaría en cada relectura. El idioma
    se detecta sobre el texto limpio, no sobre los datos de la imagen.

    `contadores`, si viene, acumula `imagenes_sacadas` y `mensajes_recortados` de
    lo que se inserta de verdad (no de lo que sólo se relee).
    """
    entrantes, marcas = _entrantes(mensajes, ventana)
    faltantes = entrantes - existentes  # la resta de Counter descarta los <= 0

    if contadores is not None:
        for clave, veces in faltantes.items():
            con_imagen, recortado = marcas[clave]
            contadores["imagenes_sacadas"] = contadores.get("imagenes_sacadas", 0) + veces * con_imagen
            contadores["mensajes_recortados"] = contadores.get("mensajes_recortados", 0) + veces * recortado

    a_insertar = [
        {"id_t": id_t, "message_m": texto, "date_m": fecha,
         **_idioma_de(texto, idioma_de)}
        for (texto, fecha), veces in faltantes.items()
        for _ in range(veces)
    ]
    if a_insertar:
        session.execute(insert(Message), a_insertar)
    return len(a_insertar)


# Un hilo que perdería más de esta fracción de lo que tiene guardado, y más de
# `FRENO_MINIMO` mensajes, no se toca: queda para revisarlo a mano. Una lectura
# que vuelve casi vacía es más probable que sea una falla que un borrado real, y
# borrar no tiene vuelta atrás.
FRENO_FRACCION = 0.5
FRENO_MINIMO = 20


class Reconciliacion(NamedTuple):
    """Qué hizo `reconciliar_mensajes`.

    Si `frenado`, no se escribió nada y `borrados` es lo que se habría borrado.
    """
    insertados: int
    borrados: int
    frenado: bool
    guardados: int  # los que había en el rango antes de reconciliar


def _frena(a_borrar: int, guardados: int) -> bool:
    return a_borrar > FRENO_MINIMO and a_borrar > guardados * FRENO_FRACCION


def reconciliar_mensajes(session: Session, id_t: int,
                         mensajes: list[tuple[str, datetime]],
                         rango: tuple[datetime, datetime],
                         idioma_de=None,
                         contadores: dict | None = None,
                         forzar: bool = False) -> Reconciliacion:
    """Deja el hilo, dentro de `rango`, igual a lo que trae la fuente.

    Empareja como `insertar_mensajes`, por `(texto, fecha)` y por cantidad: lo
    que coincide conserva su `id_m`, lo que falta se inserta y lo que sobra se
    borra con `borrar_mensajes`. Entre copias iguales se borran las de `id_m`
    más alto, así los snapshots más viejos conservan las suyas.

    Es sólo para una lectura **completa**: si la lectura se cortó, que un
    mensaje no haya venido no quiere decir que ya no exista.

    Si el borrado activa el freno (`_frena`), no se escribe nada, ni siquiera
    lo nuevo, y se devuelve `frenado=True`. `forzar` lo saltea: es para cuando
    la fuente dijo explícitamente que no hay nada, o alguien lo confirmó a mano.

    No hace commit.
    """
    inicio, fin = rango
    filas = (
        session.query(Message.id_m, Message.message_m, Message.date_m)
        .filter(Message.id_t == id_t,
                Message.date_m >= inicio, Message.date_m < fin)
        .order_by(Message.id_m)
        .all()
    )
    ids_por_clave: dict = {}
    for f in filas:
        ids_por_clave.setdefault((f.message_m, f.date_m), []).append(f.id_m)
    guardados = Counter({clave: len(ids) for clave, ids in ids_por_clave.items()})

    entrantes, _ = _entrantes(mensajes, rango)
    a_borrar = [id_m
                for clave, veces in (guardados - entrantes).items()
                for id_m in ids_por_clave[clave][-veces:]]

    if not forzar and _frena(len(a_borrar), len(filas)):
        return Reconciliacion(0, len(a_borrar), True, len(filas))

    insertados = insertar_mensajes(session, id_t, mensajes, guardados, rango,
                                   idioma_de=idioma_de, contadores=contadores)
    borrar_mensajes(session, a_borrar)
    return Reconciliacion(insertados, len(a_borrar), False, len(filas))


def borrar_mensajes(session: Session, ids: list[int], lote: int = 1_000) -> int:
    """Borra mensajes con lo que cuelga de ellos: sus versiones limpias
    (`message_versions`) y sus asignaciones a tópicos (`message_dt`).

    Baja también `msg_qtty_ss` de cada snapshot cuyo corte los incluía. El corte
    sigue siendo el mismo, y el conteo vuelve a coincidir con lo que hay debajo,
    que es contra lo que comparan `verificar_snapshot` y el import incremental.

    De a lotes, para que el `IN` no crezca sin techo. No hace commit.
    """
    ids = sorted(set(ids))
    if not ids:
        return 0

    for i in range(0, len(ids), lote):
        tramo = ids[i:i + lote]
        for modelo in (MessageVersion, MessageTopic, Message):
            (session.query(modelo)
             .filter(modelo.id_m.in_(tramo))
             .delete(synchronize_session=False))

    snapshots = (
        session.query(Snapshot.id_ss, Snapshot.max_id_m_ss)
        .filter(Snapshot.msg_qtty_ss.isnot(None),
                Snapshot.max_id_m_ss >= ids[0])
        .all()
    )
    for id_ss, corte in snapshots:
        debajo = bisect_right(ids, corte)
        (session.query(Snapshot)
         .filter(Snapshot.id_ss == id_ss)
         .update({Snapshot.msg_qtty_ss: Snapshot.msg_qtty_ss - debajo},
                 synchronize_session=False))
    return len(ids)


# ── Sólo para backend/orchestrators/collection/backfill_idioma.py ─────────────
# Script de una sola vez. Se borran junto con él: desde que `Corrida.guardar()`
# clasifica al insertar, un mensaje nace con idioma y esto no vuelve a hacer falta.

def mensajes_sin_idioma(session: Session, limite: int, desde_id: int = 0):
    """Un lote de `(id_m, message_m)` sin clasificar, por id creciente.

    Pagina por `id_m > desde_id` y no por OFFSET: el backfill escribe sobre lo
    mismo que lee, y con OFFSET cada lote se correría dejando filas sin visitar.
    """
    return (
        session.query(Message.id_m, Message.message_m)
        .filter(Message.language_m.is_(None), Message.id_m > desde_id)
        .order_by(Message.id_m)
        .limit(limite)
        .all()
    )


def contar_mensajes_sin_idioma(session: Session) -> int:
    """Cuántos quedan sin clasificar, para mostrar avance."""
    return (
        session.query(func.count(Message.id_m))
        .filter(Message.language_m.is_(None))
        .scalar()
    )


_FILAS_POR_UPDATE = 1_000  # por sentencia; ver el porqué en el docstring de abajo


def guardar_idiomas(session: Session, clasificados: list[dict]) -> int:
    """Escribe idioma y probabilidad de un lote (`id_m`, `language_m`,
    `language_probability_m`). No hace commit.

    Un UPDATE con CASE por cada mil filas, no fila por fila: `bulk_update_mappings`
    hace un round-trip por mensaje, y medido sobre 5.000 filas eso eran 25s contra
    14s del clasificador — el costo dominante era la espera a la base, no el
    trabajo. Lo que no se pudo clasificar no se manda: queda en NULL para poder
    reintentarse después.
    """
    if not clasificados:
        return 0

    for inicio in range(0, len(clasificados), _FILAS_POR_UPDATE):
        tramo = clasificados[inicio:inicio + _FILAS_POR_UPDATE]
        ids = [f["id_m"] for f in tramo]
        session.execute(
            update(Message)
            .where(Message.id_m.in_(ids))
            .values(
                language_m=case(
                    {f["id_m"]: f["language_m"] for f in tramo},
                    value=Message.id_m),
                language_probability_m=case(
                    {f["id_m"]: f["language_probability_m"] for f in tramo},
                    value=Message.id_m),
            )
            .execution_options(synchronize_session=False)
        )
    return len(clasificados)

# ── Fin del bloque del backfill de idioma ────────────────────────────────────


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
    params = run.params_r or {}
    return {
        "idiomas": params.get("idiomas") or None,
        "prob_min": params.get("prob_min"),
        "prob_max": params.get("prob_max"),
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
    return {"foros": (run.params_r or {}).get("foros")}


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

    params = run.params_r or {}
    if params.get("fecha_inicio"):
        # Fuerza la hora a 00:00:00, mismo criterio que _query_mensajes_filtrados.
        inicio_dia = datetime.combine(date.fromisoformat(params["fecha_inicio"]), time.min)
        query = query.filter(Message.date_m >= inicio_dia)
    if params.get("fecha_fin"):
        # Fuerza la hora a 23:59:59.999999: si no, un date_m con hora >00:00
        # ese día queda afuera al comparar contra la fecha "pelada".
        fin_dia = datetime.combine(date.fromisoformat(params["fecha_fin"]), time.max)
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

    params = run.params_r or {}
    if params.get("fecha_inicio"):
        # Fuerza la hora a 00:00:00, mismo criterio que mensajes_para_run.
        inicio_dia = datetime.combine(date.fromisoformat(params["fecha_inicio"]), time.min)
        query = query.filter(Message.date_m >= inicio_dia)
    if params.get("fecha_fin"):
        # Fuerza la hora a 23:59:59.999999.
        fin_dia = datetime.combine(date.fromisoformat(params["fecha_fin"]), time.max)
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


# ============================================================
# CONFIG — ventana de recolección
# ============================================================

# Uruguay no tiene horario de verano desde 2015, así que el offset fijo es
# exacto. Mismo criterio que `docker-compose.yml`, que tampoco usa el nombre de
# la zona porque la imagen no trae las tablas de husos.


_OFFSET_UY = timedelta(hours=3)

# --- Lectura ---

def _valor_config(session: Session, clave: str) -> str:
    valor = session.query(Config.value_cfg).filter(Config.key_cfg == clave).scalar()
    if valor is None:
        raise LookupError(f"Falta la clave {clave!r} en `config`")
    return valor


def ventana_del_corpus(session: Session) -> tuple[datetime, datetime]:
    """El año que se está recolectando, como `[inicio, fin)` **en UTC**.

    Un mensaje entra si su fecha cae dentro. Se guarda en UTC porque es lo que
    entregan todas las fuentes, y los bordes se calculan sobre medianoche
    uruguaya porque "los mensajes de 2019" significa el año tal como se vivió
    acá.

    Es una ventana de un año y no un piso abierto: un año pasado **cierra de
    verdad**, nada nuevo puede fecharse ahí, y por eso un snapshot sobre él es
    un período completo y no un corte arbitrario.
    """
    anio = int(_valor_config(session, "anio_en_curso"))
    return (datetime(anio, 1, 1) + _OFFSET_UY,
            datetime(anio + 1, 1, 1) + _OFFSET_UY)


def ventana_cambiada_en(session: Session) -> datetime:
    """Cuándo se movió la ventana por última vez.

    Una marca de completitud anterior no vale: se hizo sobre otro año. Sin esto,
    al pasar de 2019 a 2020 cada hilo se saltearía porque su señal no cambió, y
    el año nuevo no se recolectaría nunca.
    """
    return datetime.fromisoformat(_valor_config(session, "ventana_cambiada_en"))


def config_de_recoleccion(session: Session) -> dict:
    """El estado del corpus: desde dónde arrancó, qué año va y qué cubre."""
    inicio, fin = ventana_del_corpus(session)
    return {
        "anio": int(_valor_config(session, "anio_en_curso")),
        "anio_inicio": int(_valor_config(session, "anio_inicio_corpus")),
        "ventana": (inicio, fin),
        "cambiada_en": ventana_cambiada_en(session),
    }

# --- Modificación ---

def _mensaje_de_ventana(desde: int, hasta: int, piso_nuevo: int | None) -> str:
    """Qué implica este movimiento, según hacia dónde va.

    No es lo mismo saltear que volver: uno deja un hueco que nadie va a llenar,
    el otro rehace trabajo ya hecho. El texto sale de acá y no de la API porque
    es dominio, no presentación — la misma frase sirve para un log.
    """
    invalidadas = ("Todas las marcas de completitud quedaron invalidadas: la "
                   "próxima corrida vuelve a recorrer el catálogo entero.")

    if hasta == desde:
        cuerpo = (f"La ventana sigue en {desde}: lo que se rehace es la "
                  f"recorrida, no los mensajes. ")
    elif hasta == desde + 1:
        cuerpo = f"Ventana movida de {desde} a {hasta}. "
    elif hasta > desde:
        salteados = (f"{desde + 1} queda" if hasta == desde + 2
                     else f"{desde + 1}–{hasta - 1} quedan")
        cuerpo = (f"Ventana saltada de {desde} a {hasta}: {salteados} sin "
                  f"recolectar. Ese hueco no se nota después —lo único visible es "
                  f"que tienen menos mensajes de los que deberían—, así que "
                  f"conviene anotarlo en algún lado. ")
    else:
        cuerpo = (f"Ventana vuelta de {desde} a {hasta}, un año que ya se había "
                  f"dado por cerrado. No se sobrescribe nada: el recolector relee y "
                  f"suma sólo lo que falta. Lo que cambia es que cualquier "
                  f"snapshot tomado sobre {hasta} deja de representar el año "
                  f"completo, porque lo que entre ahora queda por encima de su "
                  f"corte. ")

    piso = f" El piso del corpus bajó a {piso_nuevo}." if piso_nuevo is not None else ""
    return cuerpo + invalidadas + piso


def avanzar_ventana(session: Session, anio: int, forzar: bool = False) -> dict:
    """Mueve la ventana e **invalida las marcas en la misma transacción**: si el
    año cambia y `ventana_cambiada_en` no se actualiza, cada hilo se saltea
    porque su señal no cambió, y el año nuevo no se recolecta. Sin error y sin
    log.

    Sin `forzar`, sólo se avanza de a un año —saltear uno deja un hueco que
    después no se nota—. Con `forzar` esa guarda se puede saltar a propósito;
    qué implica cada dirección (adelante, atrás, mismo año) está en el README
    del orquestador y en el diálogo del frontend que lo pide, no acá.

    Si el año forzado queda por debajo de `anio_inicio_corpus`, el piso baja con
    él en la misma transacción: si no, `config` mentiría sobre dónde empieza el
    corpus.
    """
    actual = int(_valor_config(session, "anio_en_curso"))

    if anio == actual and not forzar:
        return {"anio": anio, "cambio": False}

    if anio != actual + 1 and not forzar:
        raise ValueError(
            f"La ventana está en {actual} y sólo puede avanzar a {actual + 1}. "
            f"Saltar a {anio} dejaría un hueco en el corpus. Si es a propósito, "
            f"mandá `forzar`."
        )

    momento = datetime.now()
    session.query(Config).filter(Config.key_cfg == "anio_en_curso").update(
        {Config.value_cfg: str(anio)}, synchronize_session=False)
    session.query(Config).filter(Config.key_cfg == "ventana_cambiada_en").update(
        {Config.value_cfg: momento.isoformat(timespec="seconds")},
        synchronize_session=False)

    piso = int(_valor_config(session, "anio_inicio_corpus"))
    piso_nuevo = anio if anio < piso else None
    if piso_nuevo is not None:
        session.query(Config).filter(Config.key_cfg == "anio_inicio_corpus").update(
            {Config.value_cfg: str(piso_nuevo)}, synchronize_session=False)

    return {"anio": anio, "cambio": True, "desde": actual, "cambiada_en": momento,
            "forzado": forzar, "piso_nuevo": piso_nuevo,
            "mensaje": _mensaje_de_ventana(actual, anio, piso_nuevo)}


# ============================================================
# SNAPSHOT
# ============================================================

# --- Lectura ---

def listar_snapshots(session: Session):
    """Todos los snapshots, del más reciente al más viejo."""
    return session.query(Snapshot).order_by(Snapshot.id_ss.desc()).all()

# --- Creación ---

def crear_snapshot(session: Session, name_ss: str, desc_ss: str | None = None):
    """Fija un corte del corpus: los mensajes hasta el `id_m` más alto de ahora.

    El corte es por orden de inserción, no por fecha del mensaje. `msg_qtty_ss` no
    se recalcula: lo baja `borrar_mensajes` cuando borra por debajo del corte, y
    un borrado por otro camino lo deja mintiendo. El COUNT tarda unos segundos.
    No hace commit.
    """
    max_id_m = session.query(func.max(Message.id_m)).scalar()
    if max_id_m is None:
        raise ValueError("No se puede crear un snapshot sobre un corpus vacío")

    cantidad = (
        session.query(func.count(Message.id_m))
        .filter(Message.id_m <= max_id_m)
        .scalar()
    )

    nuevo = Snapshot(
        name_ss=name_ss,
        desc_ss=desc_ss,
        max_id_m_ss=max_id_m,
        msg_qtty_ss=cantidad,
        date_ss=func.now(),  # el reloj de la base, no el del contenedor
    )
    session.add(nuevo)
    session.flush()  # id_ss queda disponible sin commit
    return nuevo


# ============================================================
# PREPROCESSING — módulo de preprocesamiento
# ============================================================

# --- Lectura ---

def listar_modulos_preprocesamiento(session: Session):
    """Módulos + cantidad de pipelines donde aparecen, para la columna 'usado en N pipelines'."""
    return (
        session.query(
            Preprocessing.id_p, Preprocessing.name_p, Preprocessing.version_p,
            Preprocessing.desc_p, Preprocessing.date_p,
            func.count(PipelineSequence.id_pp).label("pipelines_count"),
        )
        .outerjoin(PipelineSequence, PipelineSequence.id_p == Preprocessing.id_p)
        .group_by(Preprocessing.id_p)
        .order_by(Preprocessing.name_p)
        .all()
    )


def obtener_modulo_preprocesamiento(session: Session, id_p: int):
    return session.query(Preprocessing).filter(Preprocessing.id_p == id_p).one_or_none()

# --- Creación ---

def crear_modulo_preprocesamiento(
    session: Session,
    name_p: str,
    version_p: str,
    desc_p: str | None = None,
    params_p: dict | None = None,
    date_p=None,
):
    """Da de alta un módulo nuevo en el catálogo de preprocesamiento.
    No hace commit: el llamador controla la transacción."""
    nuevo = Preprocessing(
        name_p=name_p,
        version_p=version_p,
        desc_p=desc_p,
        params_p=params_p,
        date_p=date_p,
    )
    session.add(nuevo)
    session.flush()  # para que nuevo.id_p quede disponible sin necesidad de commit
    return nuevo

# --- Modificación ---

def actualizar_modulo_preprocesamiento(session: Session, id_p: int, **campos):
    """
    Actualiza los campos indicados de un módulo existente.
    Campos modificables: name_p, desc_p, version_p, params_p.
    `date_p` no se toca acá a propósito: es fijo, registra cuándo se definió
    el paso y no debería cambiar al editarlo.
    Devuelve el objeto actualizado, o None si no existe.
    """
    modulo = session.query(Preprocessing).filter(Preprocessing.id_p == id_p).one_or_none()
    if modulo is None:
        return None
    campos_permitidos = {"name_p", "desc_p", "version_p", "params_p"}
    for campo, valor in campos.items():
        if campo in campos_permitidos:
            setattr(modulo, campo, valor)
    session.flush()
    return modulo

# --- Borrado ---

def eliminar_modulo_preprocesamiento(session: Session, id_p: int):
    """
    Borra un módulo del catálogo. Lanza ValueError si el módulo está en uso
    en algún pipeline (hay que sacarlo de la secuencia antes de borrarlo, para
    no dejar pipelines con pasos huérfanos).
    Devuelve el objeto borrado, o None si no existía.
    """
    modulo = session.query(Preprocessing).filter(Preprocessing.id_p == id_p).one_or_none()
    if modulo is None:
        return None
    en_uso = session.query(PipelineSequence).filter(PipelineSequence.id_p == id_p).count()
    if en_uso:
        raise ValueError(
            f"El módulo {id_p} está en uso en {en_uso} pipeline(s); sacalo de ahí antes de borrarlo."
        )
    session.delete(modulo)
    session.flush()
    return modulo


# ============================================================
# PREPROCESSING PIPELINE
# ============================================================

# --- Lectura ---

def listar_pipelines(session: Session):
    return (
        session.query(
            PreprocessingPipeline.id_pp, PreprocessingPipeline.name_pp,
            PreprocessingPipeline.desc_pp,
            func.count(PipelineSequence.id_p).label("steps_count"),
        )
        .outerjoin(PipelineSequence, PipelineSequence.id_pp == PreprocessingPipeline.id_pp)
        .group_by(PreprocessingPipeline.id_pp)
        .order_by(PreprocessingPipeline.name_pp)
        .all()
    )


def listar_pipelines_combo(session: Session):
    """Pipelines de preprocesamiento, sin agregaciones — para un <select>.

    No es `listar_pipelines`: esa devuelve filas con `steps_count` para la
    tabla de administración, join que acá no hace falta ni conviene pagar.
    """
    return (
        session.query(PreprocessingPipeline)
        .order_by(PreprocessingPipeline.id_pp)
        .all()
    )


def obtener_pipeline_con_pasos(session: Session, id_pp: int):
    """Pipeline + sus pasos ordenados por order_ps, con el detalle del módulo (join a Preprocessing)."""
    pipeline = (
        session.query(PreprocessingPipeline)
        .filter(PreprocessingPipeline.id_pp == id_pp)
        .one_or_none()
    )
    if pipeline is None:
        return None
    pasos = (
        session.query(
            PipelineSequence.order_ps, Preprocessing.id_p, Preprocessing.name_p,
            Preprocessing.version_p, Preprocessing.params_p,
        )
        .join(Preprocessing, Preprocessing.id_p == PipelineSequence.id_p)
        .filter(PipelineSequence.id_pp == id_pp)
        .order_by(PipelineSequence.order_ps)
        .all()
    )
    return pipeline, pasos

# --- Creación ---

def crear_pipeline(session: Session, name_pp: str, desc_pp: str | None = None):
    """
    Crea un pipeline nuevo, sin pasos. Los pasos se agregan después con
    `reemplazar_secuencia_pipeline`.
    No hace commit: el llamador controla la transacción.
    """
    nuevo = PreprocessingPipeline(name_pp=name_pp, desc_pp=desc_pp)
    session.add(nuevo)
    session.flush()  # para que nuevo.id_pp quede disponible sin necesidad de commit
    return nuevo

# --- Modificación ---

def actualizar_pipeline(session: Session, id_pp: int, **campos):
    """
    Actualiza name_pp / desc_pp de un pipeline existente.
    Devuelve el objeto actualizado, o None si no existe.
    """
    pipeline = (
        session.query(PreprocessingPipeline)
        .filter(PreprocessingPipeline.id_pp == id_pp)
        .one_or_none()
    )
    if pipeline is None:
        return None
    campos_permitidos = {"name_pp", "desc_pp"}
    for campo, valor in campos.items():
        if campo in campos_permitidos:
            setattr(pipeline, campo, valor)
    session.flush()
    return pipeline


def reemplazar_secuencia_pipeline(session: Session, id_pp: int, secuencia: list[int]):
    """
    Reemplaza por completo la secuencia de pasos de un pipeline.

    `secuencia` es una lista ordenada de `id_p`; la posición en la lista
    define `order_ps` (empezando en 1). Cubre en una sola operación los casos
    de agregar, quitar y reordenar pasos: siempre se manda la lista final
    deseada.

    No permite módulos repetidos, porque la PK de `pipeline_sequence` es
    (id_p, id_pp): un mismo módulo no puede aparecer dos veces en el mismo
    pipeline. Tampoco permite `id_p` que no existan en el catálogo.

    Borra la secuencia anterior y crea la nueva dentro de la misma
    transacción (no hace commit acá), para no dejar el pipeline en un estado
    intermedio si algo falla a mitad de camino.

    Devuelve el pipeline, o None si no existe.
    """
    pipeline = (
        session.query(PreprocessingPipeline)
        .filter(PreprocessingPipeline.id_pp == id_pp)
        .one_or_none()
    )
    if pipeline is None:
        return None

    if len(secuencia) != len(set(secuencia)):
        raise ValueError("Un mismo módulo no puede aparecer más de una vez en el pipeline.")

    if secuencia:
        existentes = {
            id_p
            for (id_p,) in session.query(Preprocessing.id_p)
            .filter(Preprocessing.id_p.in_(secuencia))
            .all()
        }
        faltantes = set(secuencia) - existentes
        if faltantes:
            raise ValueError(f"Módulo(s) inexistente(s): {sorted(faltantes)}")

    session.query(PipelineSequence).filter(PipelineSequence.id_pp == id_pp).delete()
    session.flush()
    for orden, id_p in enumerate(secuencia, start=1):
        session.add(PipelineSequence(id_p=id_p, id_pp=id_pp, order_ps=orden))
    session.flush()
    return pipeline

# --- Borrado ---

def eliminar_pipeline(session: Session, id_pp: int):
    """
    Borra un pipeline junto con su secuencia de pasos. Lanza ValueError si el
    pipeline ya tiene mensajes procesados (`message_versions`) o runs
    asociados, para no perder trazabilidad de resultados ya generados.
    Devuelve el objeto borrado, o None si no existía.
    """
    pipeline = (
        session.query(PreprocessingPipeline)
        .filter(PreprocessingPipeline.id_pp == id_pp)
        .one_or_none()
    )
    if pipeline is None:
        return None
    if pipeline.messages_clean_n or pipeline.run_n:
        raise ValueError(
            f"El pipeline {id_pp} ya tiene mensajes procesados o runs asociados; no se puede borrar."
        )
    session.query(PipelineSequence).filter(PipelineSequence.id_pp == id_pp).delete()
    session.delete(pipeline)
    session.flush()
    return pipeline


# ============================================================
# SCHEDULE
# ============================================================

# A esta hora arranca el día: todo lo que quedó cerrado vuelve a READY. ERROR no,
# que es lo que persiste una parada hasta que alguien la levante.
HORA_RESET = time(0, 30)

# Hasta cuándo tiene sentido que un job arranque, contado desde su ventana. Pasada
# esa franja no arranca: reactivar tras una parada no relanza el día entero.
#
# Tiene que ser mayor que (HORA_RESET - la ventana más temprana), o ese job vence
# antes de que el reset lo habilite y no corre nunca.
MAX_EXECUTION_TIME = timedelta(hours=2)

_UN_DIA = timedelta(days=1)


def _desde_medianoche(hora: time) -> timedelta:
    """La hora del día como lo que va desde medianoche hasta ella."""
    return timedelta(hours=hora.hour, minutes=hora.minute, seconds=hora.second)


def ultima_ventana_valida(max_execution: timedelta = MAX_EXECUTION_TIME) -> time:
    """La hora más tardía que todavía deja entrar la franja entera en el día."""
    total = int((_UN_DIA - max_execution).total_seconds())
    return time(total // 3600, (total % 3600) // 60, total % 60)


def validar_ventana(hora_inicio: time | None,
                    max_execution: timedelta = MAX_EXECUTION_TIME,
                    hora_reset: time = HORA_RESET) -> str | None:
    """Por qué esta hora no sirve como ventana, o None si sirve. Detalle de los
    dos límites en el README del orquestador.

    - **La franja no cruza medianoche.** `proximo_schedule` arma el límite con
      `ADDTIME`, que no da la vuelta al día: 23:30 con franja de dos horas da
      `25:30:00`, que MariaDB acepta pero `CURTIME()` nunca alcanza. El job
      queda elegible sólo hasta las 23:59:59. Sin error y sin log.
    - **La franja tiene que sobrevivir al reset.** Un job con ventana anterior a
      `hora_reset` recién vuelve a READY a esa hora; si ya venció, no corre
      nunca. No pasa con los valores de hoy, pero se enciende si alguien mueve
      el reset.

    Devuelve texto y no lanza: quien llama decide si es un 400, una advertencia
    o una línea de log.
    """
    if hora_inicio is None:
        return None

    inicio = _desde_medianoche(hora_inicio)

    if inicio + max_execution > _UN_DIA:
        quedan = int((_UN_DIA - inicio).total_seconds()) // 60
        franja = int(max_execution.total_seconds()) // 60
        return (
            f"Una ventana a las {hora_inicio.strftime('%H:%M')} no entra en el día: "
            f"la franja termina después de medianoche y CURTIME() nunca pasa de "
            f"23:59:59, así que el job podría arrancar sólo durante {quedan} min "
            f"en vez de {franja}. La hora más tardía posible es "
            f"{ultima_ventana_valida(max_execution).strftime('%H:%M')}."
        )

    reset = _desde_medianoche(hora_reset)
    if inicio < reset and inicio + max_execution <= reset:
        return (
            f"Una ventana a las {hora_inicio.strftime('%H:%M')} vence antes del "
            f"reset de las {hora_reset.strftime('%H:%M')}, que es cuando el job "
            f"vuelve a READY: no llegaría a arrancar nunca."
        )

    return None


# --- Lectura ---

def listar_schedules(session: Session):
    """
    Todos los schedules registrados, junto con el nombre de la red social
    a la que pertenecen.

    Ordenados por hora de ventana y no por id: es el orden real en que corren,
    porque `proximo_schedule` elige por esa misma columna. El desempate por
    `id_schedule` no es de adorno — dos jobs a la misma hora quedarían en orden
    indefinido entre consultas, y el frontend usa el id como key de sus botones.
    """
    return (
        session.query(
            Schedule.id_schedule,
            SocialMedia.name_sm.label("red_social"),
            Schedule.id_sm,
            Schedule.service_s,
            Schedule.enabled_s,
            Schedule.window_start_time_s,
            Schedule.last_run_s,
            Schedule.status_s,
        )
        .join(SocialMedia, SocialMedia.id_sm == Schedule.id_sm)
        .order_by(Schedule.window_start_time_s, Schedule.id_schedule)
        .all()
    )


def obtener_schedule(session: Session, id_schedule: int):
    """
    Detalle de un schedule por su PK.
    Devuelve None si no existe.
    """
    return (
        session.query(
            Schedule.id_schedule,
            SocialMedia.name_sm.label("red_social"),
            Schedule.id_sm,
            Schedule.service_s,
            Schedule.enabled_s,
            Schedule.window_start_time_s,
            Schedule.last_run_s,
            Schedule.status_s,
        )
        .join(SocialMedia, SocialMedia.id_sm == Schedule.id_sm)
        .filter(Schedule.id_schedule == id_schedule)
        .one_or_none()
    )


def schedules_colgados(session: Session) -> list[str]:
    """Los que quedaron en RUNNING. Sólo tiene sentido al arrancar: con un
    worker único, todavía no hay nadie ejecutando nada.
    """
    filas = (
        session.query(Schedule.id_schedule, Schedule.service_s)
        .filter(Schedule.status_s == "RUNNING")
        .order_by(Schedule.id_schedule)
        .all()
    )
    return [f"schedule:{f.id_schedule} — {f.service_s}" for f in filas]


def hay_schedules_en_error(session: Session) -> bool:
    """Si queda alguno en ERROR, la parada sigue vigente."""
    return (
        session.query(Schedule.id_schedule)
        .filter(Schedule.status_s == "ERROR")
        .first()
    ) is not None


def proximo_schedule(session: Session, max_execution: timedelta):
    """El próximo a ejecutar, o None.

    La franja va de `window_start_time_s` hasta esa hora más `max_execution`;
    pasada, ya no arranca. Sin guarda diaria: con un reset por día, el estado
    alcanza.
    """
    limite = func.addtime(Schedule.window_start_time_s, _como_time(max_execution))
    return (
        session.query(Schedule)
        .join(SocialMedia, SocialMedia.id_sm == Schedule.id_sm)
        .filter(
            # La red retirada gana sobre el schedule habilitado. Son dos
            # decisiones de distinto nivel —"esta red no se recolecta más" contra
            # "este job está pausado"— y la de arriba no se puede dejar colgando
            # de que alguien se acuerde de pausar todos sus jobs.
            SocialMedia.enabled_sm.is_(True),
            Schedule.enabled_s.is_(True),
            Schedule.status_s == "READY",
            func.curtime() >= Schedule.window_start_time_s,
            func.curtime() < limite,
        )
        .order_by(Schedule.window_start_time_s)
        .first()
    )

def solapamientos(session: Session,
                  max_execution: timedelta = MAX_EXECUTION_TIME) -> list[dict]:
    """Pares de schedules habilitados cuyas ventanas quedan demasiado juntas.

    Con un worker único, dos jobs nunca se pisan: el segundo espera a que
    termine el primero. Lo que pierde es franja — si el primero usa toda la
    suya, al segundo le queda exactamente el hueco entre las dos ventanas.
    Informa y no bloquea: es el peor caso, no la regla, y hay configuraciones
    ajustadas que son deliberadas.

    Comparar cada uno contra el anterior alcanza: los huecos se suman, así que
    un par no consecutivo demasiado cerca ya sale reportado por el consecutivo
    que tienen en el medio.
    """
    filas = (
        session.query(
            Schedule.id_schedule,
            SocialMedia.name_sm.label("red_social"),
            Schedule.service_s,
            Schedule.window_start_time_s,
        )
        .join(SocialMedia, SocialMedia.id_sm == Schedule.id_sm)
        .filter(Schedule.enabled_s.is_(True))
        .order_by(Schedule.window_start_time_s, Schedule.id_schedule)
        .all()
    )

    franja_min = int(max_execution.total_seconds()) // 60
    avisos = []
    for previo, actual in zip(filas, filas[1:]):
        hueco = _desde_medianoche(actual.window_start_time_s) - _desde_medianoche(previo.window_start_time_s)
        if hueco >= max_execution:
            continue
        hueco_min = int(hueco.total_seconds()) // 60
        avisos.append({
            "ids": [previo.id_schedule, actual.id_schedule],
            "hueco_min": hueco_min,
            "franja_min": franja_min,
            "mensaje": (
                f"«{actual.service_s}» ({actual.window_start_time_s.strftime('%H:%M')}) "
                f"abre a {hueco_min} min de «{previo.service_s}» "
                f"({previo.window_start_time_s.strftime('%H:%M')}). Con un solo "
                f"worker, si el primero usa toda su franja al segundo le quedan "
                f"esos {hueco_min} min en vez de {franja_min}."
            ),
        })
    return avisos


# --- Creación ---

def crear_schedule(
    session: Session,
    id_sm: int,
    service_s: str,
    enabled_s: bool = True,
    window_start_time_s=None,
    status_s: str | None = None,
):
    """
    Inserta un schedule nuevo para una red social. Una red puede tener varios.
    No hace commit: el llamador controla la transacción.

    Si no se indica `status_s`, la columna queda librada a su default ('READY')
    en vez de recibir un NULL explícito: `status_s` es NOT NULL, y un schedule
    nuevo nace justamente pendiente de ejecutar.
    """
    nuevo = Schedule(
        id_sm=id_sm,
        service_s=service_s,
        enabled_s=enabled_s,
        window_start_time_s=window_start_time_s,
        **({"status_s": status_s} if status_s is not None else {}),
    )
    session.add(nuevo)
    session.flush()  # id_schedule queda disponible sin commit
    return nuevo

# --- Modificación ---

def actualizar_schedule(
    session: Session,
    id_schedule: int,
    **campos,
):
    """
    Actualiza los campos indicados de un schedule existente.
    Campos modificables: service_s, enabled_s, window_start_time_s, status_s.
    No hace commit: el llamador controla la transacción.
    Devuelve el objeto actualizado, o None si no existe.
    """
    schedule = session.query(Schedule).filter(Schedule.id_schedule == id_schedule).one_or_none()
    if schedule is None:
        return None
    campos_permitidos = {"service_s", "enabled_s", "window_start_time_s", "status_s"}
    for campo, valor in campos.items():
        if campo in campos_permitidos:
            setattr(schedule, campo, valor)
    session.flush()
    return schedule


def detener_todo(session: Session) -> int:
    """Todos los schedules a ERROR: una recolección cortada pudo dejar marcas de
    actualización adelantadas, y eso no se detecta después.

    No toca `last_run_s`: la parada no es una corrida.
    """
    return (
        session.query(Schedule)
        .update({Schedule.status_s: "ERROR"}, synchronize_session=False)
    )


def reactivar_todos(session: Session) -> int:
    """Todos a READY. Los que ya vencieron su franja no arrancan igual."""
    return (
        session.query(Schedule)
        .update({Schedule.status_s: "READY"}, synchronize_session=False)
    )


def _como_time(delta: timedelta) -> str:
    """timedelta -> "HH:MM:SS", que es lo que entiende ADDTIME."""
    total = int(delta.total_seconds())
    return f"{total // 3600:02d}:{(total % 3600) // 60:02d}:{total % 60:02d}"


def _ultimo_borde(hora_reset: time):
    """El último cruce de la hora de reset: hoy si ya pasó, ayer si no."""
    h = hora_reset.strftime("%H:%M:%S")
    return case(
        (func.curtime() >= h, func.timestamp(func.curdate(), h)),
        else_=func.timestamp(func.date_sub(func.curdate(), text("INTERVAL 1 DAY")), h),
    )


def resetear_schedules(session: Session, hora_reset: time) -> int:
    """Devuelve a READY lo que cerró antes del último reset.

    ERROR queda afuera: es lo que persiste una parada. Idempotente.
    """
    return (
        session.query(Schedule)
        .filter(
            Schedule.status_s.in_(("FINISHED", "INTERRUPTED")),
            or_(
                Schedule.last_run_s.is_(None),
                Schedule.last_run_s < _ultimo_borde(hora_reset),
            ),
        )
        .update({Schedule.status_s: "READY"}, synchronize_session=False)
    )


def iniciar_schedule(session: Session, id_schedule: int) -> None:
    """RUNNING es además el lock: sin él una recolección larga se redispararía."""
    (
        session.query(Schedule)
        .filter(Schedule.id_schedule == id_schedule)
        .update({Schedule.status_s: "RUNNING"}, synchronize_session=False)
    )


def cerrar_schedule(session: Session, id_schedule: int, estado: str) -> None:
    """Cierra la corrida. `last_run_s` se sella acá y no al arrancar: es contra
    esa marca que el reset decide si el job ya cerró en el día en curso."""
    (
        session.query(Schedule)
        .filter(Schedule.id_schedule == id_schedule)
        .update({Schedule.status_s: estado, Schedule.last_run_s: func.now()},
                synchronize_session=False)
    )


# --- Borrado ---

def borrar_schedule(session: Session, id_schedule: int) -> None:
    """Baja de un schedule. No hace commit.

    Ninguna tabla lo referencia, así que no arrastra corpus. Los logs de sus
    corridas quedan en el volumen: la API los monta en sólo lectura y siguen
    siendo el historial de lo que pasó.

    RUNNING y ERROR lo impiden — el motivo de cada uno va en el mensaje de la
    excepción, no acá.
    """
    fila = session.get(Schedule, id_schedule)
    if fila is None:
        raise LookupError(f"No existe el schedule {id_schedule}")

    if fila.status_s == "RUNNING":
        raise ValueError(
            f"El schedule {id_schedule} está corriendo ahora mismo. Borrarlo "
            f"dejaría la corrida sin dónde cerrar. Esperá a que termine."
        )

    if fila.status_s == "ERROR":
        raise ValueError(
            f"El schedule {id_schedule} está en ERROR, que es lo que mantiene "
            f"detenido al orquestador hasta que alguien revise qué pasó. "
            f"Borrarlo levantaría la parada sin esa revisión: reactivalo "
            f"primero y después borralo."
        )

    session.delete(fila)


# ============================================================
# USER
# ============================================================

# Cada base es de una persona: su nombre sale del `USUARIO` del .env y la fila
# de `user` se crea sola la primera vez que hace falta. No hay alta manual.

# --- Lectura ---

def local_user_name() -> str | None:
    """El `USUARIO` del .env, o None si no está configurado."""
    return (os.getenv("USUARIO") or "").strip() or None

# --- Creación ---

def get_or_create_user(session: Session, name_u: str) -> User:
    """El usuario con ese nombre; lo crea si no existe. No hace commit.

    La comparación es la de la base (`utf8mb4_uca1400_ai_ci`): no distingue
    mayúsculas ni tildes, igual que la restricción única de `name_u`.
    """
    name_u = name_u.strip()
    if not name_u or len(name_u) > User.name_u.type.length:
        raise ValueError(
            f"Nombre de usuario inválido: tiene que tener entre 1 y "
            f"{User.name_u.type.length} caracteres"
        )
    user = session.query(User).filter(User.name_u == name_u).first()
    if user is None:
        user = User(name_u=name_u)
        session.add(user)
        session.flush()  # id_u queda disponible sin commit
    return user


# ============================================================
# MODEL
# ============================================================

# --- Lectura ---

def listar_modelos(session: Session):
    """Modelos de tópicos disponibles."""
    return session.query(Model).order_by(Model.id_mdl).all()

# --- Creación ---

def crear_modelo(
    session: Session,
    name_mdl: str,
    desc_mdl: str | None,
    params_mdl: dict,
    trainable_mdl: bool = True
):
    """Alta de un nuevo modelo base (algoritmo)."""
    nuevo = Model(
        name_mdl=name_mdl,
        desc_mdl=desc_mdl,
        params_mdl=params_mdl,
        trainable_mdl=trainable_mdl
    )
    session.add(nuevo)
    session.flush()
    return nuevo

# --- Modificación ---

def actualizar_modelo(session: Session, id_mdl: int, **campos):
    """
    Actualiza los campos indicados de un modelo base.
    Devuelve el objeto actualizado, o None si no existe.
    """
    modelo = session.query(Model).filter(Model.id_mdl == id_mdl).one_or_none()
    if modelo is None:
        return None
    campos_permitidos = {"name_mdl", "desc_mdl", "params_mdl", "trainable_mdl"}
    for campo, valor in campos.items():
        if campo in campos_permitidos:
            setattr(modelo, campo, valor)
    session.flush()
    return modelo

# --- Borrado ---

def eliminar_modelo(session: Session, id_mdl: int):
    """
    Borra un modelo base del catálogo. Lanza ValueError si el modelo está en uso
    por alguna instancia.
    Devuelve el objeto borrado, o None si no existía.
    """
    modelo = session.query(Model).filter(Model.id_mdl == id_mdl).one_or_none()
    if modelo is None:
        return None
        
    en_uso = session.query(ModelInstance).filter(ModelInstance.id_mdl == id_mdl).count()
    if en_uso:
        raise ValueError(
            f"El modelo {id_mdl} está en uso por {en_uso} instancia(s); "
            "elimina las instancias primero."
        )
        
    session.delete(modelo)
    session.flush()
    return modelo


# ============================================================
# MODEL INSTANCE
# ============================================================

# --- Lectura ---

def listar_model_instances(session: Session):
    """Todas las instancias de modelos, con su modelo base asociado y la lista de runs."""
    return (
        session.query(ModelInstance)
        .options(
            joinedload(ModelInstance.model_1),
            joinedload(ModelInstance.runs_n)
        )
        .order_by(ModelInstance.id_mi.desc())
        .all()
    )

# --- Creación ---

def crear_model_instance(
    session: Session,
    id_mdl: int,
    name_mi: str,
    params_mi: dict | None = None
):
    """Alta de una nueva instancia de modelo con sus hiperparámetros."""
    nuevo = ModelInstance(
        id_mdl=id_mdl,
        name_mi=name_mi,
        params_mi=params_mi,
    )
    session.add(nuevo)
    session.flush()
    return nuevo

# --- Modificación ---

def modificar_model_instance(
    session: Session,
    id_mi: int,
    name_mi: str | None = None,
    params_mi: dict | None = None
):
    """Actualiza el nombre y/o hiperparámetros de una instancia existente."""
    inst = session.query(ModelInstance).filter_by(id_mi=id_mi).first()
    if not inst:
        return None
        
    if name_mi is not None:
        inst.name_mi = name_mi
    if params_mi is not None:
        inst.params_mi = params_mi
        
    session.flush()
    return inst

# --- Borrado ---

def borrar_model_instance(session: Session, id_mi: int):
    """Elimina una instancia, siempre que no esté siendo usada en un Run."""
    inst = session.query(ModelInstance).filter_by(id_mi=id_mi).first()
    if not inst:
        return None
        
    en_uso = session.query(Run).filter(Run.id_mi == id_mi).count()
    if en_uso:
        raise ValueError(
            f"La instancia {id_mi} está en uso por {en_uso} run(s). "
            "Elimina las corridas primero."
        )
        
    session.delete(inst)
    session.flush()
    return inst


# ============================================================
# RUN
# ============================================================

# --- Lectura ---

def _run_con_nombres(session: Session):
    """Runs con sus relaciones cargadas: la vista muestra nombres, y sin
    `joinedload` cada fila dispararía cuatro consultas más."""
    return session.query(Run).options(
        joinedload(Run.preprocessing_pipeline_1),
        # model_instance_1 → model_1 para llegar al nombre del modelo base
        joinedload(Run.model_instance_1),
        joinedload(Run.snapshot_1),
        joinedload(Run.user_1),
    )


def listar_runs(session: Session):
    """Todas las corridas, de la más nueva a la más vieja."""
    return _run_con_nombres(session).order_by(Run.id_r.desc()).all()


def obtener_run(session: Session, id_r: int):
    """Una corrida por su PK. Devuelve None si no existe."""
    return _run_con_nombres(session).filter(Run.id_r == id_r).one_or_none()


def es_run_de_cluster(run: Run) -> bool:
    """Si el run se ejecuta en el cluster y no en el orquestador local: lo marca
    `crear_run(..., for_cluster=True)` con `params_r["cluster"]`."""
    return bool((run.params_r or {}).get("cluster"))


def proximo_run(session: Session):
    """El primero de la cola, o None. Sin reloj ni franja: un run es de un
    solo uso y se atiende por orden de llegada."""
    return (
        session.query(Run)
        .filter(Run.status_r == "READY")
        .order_by(Run.id_r)
        .first()
    )

# --- Creación ---

def crear_run(
    session: Session,
    id_pp: int,
    id_mi: int | None = None,
    id_ss: int | None = None,
    id_u: int | None = None,
    desc_r: str | None = None,
    params_r: dict | None = None,
    is_training_r: bool = False,
    for_cluster: bool = False,
):
    """Encola una corrida. No hace commit.

    `date_r` no se toca: la sella el orquestador al empezar. `status_r` queda
    en el default 'READY', que es lo que hace que el orquestador la levante,
    salvo con `for_cluster`: ahí nace directo en 'INTERRUPTED' —en el mismo
    INSERT, sin pasar por READY, así el orquestador no le puede ganar— y
    `params_r` lleva `"cluster": true` para que la vista la distinga de una
    que se cortó. La cierra el import del resultado (`POST /runs/{id}/importar`).

    Sin `id_u`, el run queda a nombre del `USUARIO` del .env. Si tampoco está
    configurado, queda sin autor.
    """
    if id_u is None and (name_u := local_user_name()):
        id_u = get_or_create_user(session, name_u).id_u
    if for_cluster:
        params_r = {**(params_r or {}), "cluster": True}
    nuevo = Run(
        id_pp=id_pp,
        id_mi=id_mi,
        id_ss=id_ss,
        id_u=id_u,
        desc_r=desc_r,
        params_r=params_r,
        is_training_r=is_training_r,
    )
    if for_cluster:
        nuevo.status_r = "INTERRUPTED"
    session.add(nuevo)
    session.flush()  # id_r queda disponible sin commit
    return nuevo

# --- Modificación ---

def recuperar_runs_colgados(session: Session) -> int:
    """RUNNING -> INTERRUPTED. Mismo criterio que en schedules."""
    return (
        session.query(Run)
        .filter(Run.status_r == "RUNNING")
        .update({Run.status_r: "INTERRUPTED"}, synchronize_session=False)
    )


def iniciar_run(session: Session, id_r: int) -> None:
    """Toma el run. `date_r` es cuándo se ejecutó, no cuándo se encoló."""
    (
        session.query(Run)
        .filter(Run.id_r == id_r)
        .update({Run.status_r: "RUNNING", Run.date_r: func.now()},
                synchronize_session=False)
    )


def registrar_ejecucion_cluster(session: Session, id_r: int, fecha: datetime | None = None) -> None:
    """El `date_r` de una corrida del cluster, al importar su resultado: `fecha`
    (cuándo arrancó allá) o la hora actual. No pisa una fecha que ya tenga."""
    (
        session.query(Run)
        .filter(Run.id_r == id_r, Run.date_r.is_(None))
        .update({Run.date_r: fecha or func.now()}, synchronize_session=False)
    )


def reintentar_run(session: Session, id_r: int) -> Run | None:
    """Reencola un run que terminó en ERROR: lo manda de vuelta a READY para
    que el orquestador lo levante en su próximo ciclo.

    Sólo se puede reintentar un run en ERROR. Si está en otro estado (por
    ejemplo RUNNING o READY) se rechaza: no tiene sentido resucitar algo que
    ya está corriendo o que ya está en cola.
    """
    run = session.query(Run).filter(Run.id_r == id_r).one_or_none()
    if run is None:
        return None
    if run.status_r not in ("ERROR", "INTERRUPTED"):
        raise ValueError(
            f"El run {id_r} está en estado '{run.status_r}'; sólo se puede "
            "reintentar uno en ERROR o INTERRUPTED"
        )
    run.status_r = "READY"
    session.flush()
    return run


def interrupt_run(session: Session, id_r: int) -> bool:
    """READY -> INTERRUPTED, para sacar un run de la cola sin borrarlo. Vuelve
    con `reintentar_run`.

    El UPDATE lleva el estado en el WHERE y no se lee antes: entre leer y
    escribir el orquestador puede tomarlo, y lo que está en RUNNING no se
    frena desde acá. Devuelve False si no estaba en READY (o no existe).
    """
    return bool(
        session.query(Run)
        .filter(Run.id_r == id_r, Run.status_r == "READY")
        .update({Run.status_r: "INTERRUPTED"}, synchronize_session=False)
    )


def delete_run(session: Session, id_r: int) -> None:
    """Borra un run en INTERRUPTED o ERROR. No hace commit.

    Sólo esos dos estados: READY se interrumpe primero, RUNNING lo tiene el
    orquestador y FINISHED es un resultado. Se rechaza también si tiene
    tópicos o evaluaciones: esos datos son el resultado de una corrida, no se
    tiran de rebote.

    Las `message_versions` no se tocan: cuelgan del pipeline (`id_pp`), no
    del run, y las reusa cualquier otro run con ese pipeline.

    LookupError si no existe, ValueError si no se puede borrar.
    """
    run = session.get(Run, id_r)
    if run is None:
        raise LookupError(f"Run {id_r} no encontrado")
    if run.status_r not in ("INTERRUPTED", "ERROR"):
        raise ValueError(
            f"El run {id_r} está en '{run.status_r}'; sólo se borra uno en "
            "INTERRUPTED o ERROR"
        )
    if run.dynamic_topics_n or run.evaluation_n:
        raise ValueError(
            f"El run {id_r} tiene tópicos o evaluaciones guardados; no se borra"
        )
    session.delete(run)
    session.flush()


def cerrar_run(session: Session, id_r: int, estado: str) -> None:
    """Cierra el run con su resultado.

    Al cerrar en FINISHED encola además sus evaluaciones (ver
    `enqueue_run_evaluations`). Va acá y no en cada llamador porque a
    FINISHED se llega por dos caminos —el orquestador y el import del
    cluster— y los dos tienen que disparar lo mismo.
    """
    (
        session.query(Run)
        .filter(Run.id_r == id_r)
        .update({Run.status_r: estado}, synchronize_session=False)
    )
    if estado == "FINISHED":
        enqueue_run_evaluations(session, id_r)


# ============================================================
# EVALUATION
# ============================================================

# Dos grupos: lo que `lib/evaluation` necesita leer de un run (tópicos,
# asignaciones, conteos por fuente) y la cola de `evaluation`, que el
# orquestador de procesamiento consume igual que la de `run`.

# --- Lectura: datos de un run para evaluar ---

def topics_of_run(session: Session, id_r: int):
    """Tópicos de un run, `(id_dt, name_dt, keywords_dt, is_outlier_dt)` en el
    orden en que se guardaron (el del modelo)."""
    return (
        session.query(DynamicTopic.id_dt, DynamicTopic.name_dt,
                      DynamicTopic.keywords_dt, DynamicTopic.is_outlier_dt)
        .filter(DynamicTopic.id_r == id_r)
        .order_by(DynamicTopic.id_dt)
        .all()
    )


def topic_assignments(session: Session, id_r: int) -> dict[int, int]:
    """`{id_m: id_dt}` de un run. `message_dt` guarda sólo el tópico
    dominante, así que es una entrada por mensaje."""
    rows = (
        session.query(MessageTopic.id_m, MessageTopic.id_dt)
        .join(DynamicTopic, DynamicTopic.id_dt == MessageTopic.id_dt)
        .filter(DynamicTopic.id_r == id_r)
        .all()
    )
    return {r.id_m: r.id_dt for r in rows}


def _message_counts_by_thread_and_topic(id_r: int):
    """Subquery `(id_t, id_dt, cnt)`: los mensajes del run agrupados por hilo
    y tópico ANTES de tocar thread/forum.

    Mismo criterio que `_conteo_mensajes_por_thread`, con el tópico como
    dimensión extra. El filtro por run entra por `dynamic_topics` (unas
    decenas de filas) y de ahí a `message_dt` por el índice de `id_dt`, que
    ya incluye `id_m`. El salto a `messages` es inevitable —es la única que
    sabe el hilo de cada mensaje— pero es por PK. Lo que sale tiene una fila
    por (hilo, tópico): miles, no el total de mensajes.
    """
    return (
        select(
            Message.id_t,
            MessageTopic.id_dt,
            func.count(MessageTopic.id_m).label("cnt"),
        )
        .select_from(MessageTopic)
        .join(DynamicTopic, DynamicTopic.id_dt == MessageTopic.id_dt)
        .join(Message, Message.id_m == MessageTopic.id_m)
        .where(DynamicTopic.id_r == id_r)
        .group_by(Message.id_t, MessageTopic.id_dt)
        .subquery()
    )


def topic_counts_by_source(session: Session, id_r: int) -> list[dict]:
    """Mensajes por (red, foro, tópico) de un run: el insumo del Sankey.

    Una fila por combinación con al menos un mensaje. Cuenta con COUNT y no
    sumando probabilidades porque `message_dt` guarda sólo el dominante: un
    mensaje, una fila. Los niveles red→tópico y foro→tópico son sumas sobre
    estas mismas filas.
    """
    conteo_sq = _message_counts_by_thread_and_topic(id_r)
    rows = (
        session.query(
            SocialMedia.id_sm,
            SocialMedia.name_sm.label("source"),
            Forum.id_f,
            Forum.name_f.label("forum"),
            conteo_sq.c.id_dt,
            func.sum(conteo_sq.c.cnt).label("messages"),
        )
        .select_from(conteo_sq)
        .join(Thread, Thread.id_t == conteo_sq.c.id_t)
        .join(Forum, Forum.id_f == Thread.id_f)
        .join(SocialMedia, SocialMedia.id_sm == Forum.id_sm)
        .group_by(
            SocialMedia.id_sm, SocialMedia.name_sm,
            Forum.id_f, Forum.name_f, conteo_sq.c.id_dt,
        )
        .all()
    )
    # SUM devuelve Decimal en MariaDB: se pasa a int para que sea serializable.
    return [{**r._asdict(), "messages": int(r.messages)} for r in rows]


def topic_counts_by_day(session: Session, id_r: int) -> list[dict]:
    """Mensajes por (tópico, día) de un run: el insumo de la pestaña «En el
    tiempo» de Tópicos.

    Una fila por combinación con al menos un mensaje, `{"id_dt", "dia",
    "messages"}`, con `dia` en ISO. El día es el de `date_m`, en la hora que
    guarda la base. Como en `topic_counts_by_source`, cuenta filas de
    `message_dt`, que guarda sólo el tópico dominante de cada mensaje. Agrupar
    por semana o por mes queda para quien lo usa: con días alcanza para todo y
    un run de varios años son unos miles de filas por tópico, no millones.
    """
    dia = func.date(Message.date_m).label("dia")
    rows = (
        session.query(MessageTopic.id_dt, dia, func.count().label("messages"))
        .select_from(DynamicTopic)
        .join(MessageTopic, MessageTopic.id_dt == DynamicTopic.id_dt)
        .join(Message, Message.id_m == MessageTopic.id_m)
        .filter(DynamicTopic.id_r == id_r)
        .group_by(MessageTopic.id_dt, dia)
        .all()
    )
    return [{"id_dt": r.id_dt, "dia": r.dia.isoformat() if hasattr(r.dia, "isoformat") else str(r.dia),
             "messages": int(r.messages)} for r in rows]


def topic_messages(session: Session, id_r: int, id_dt: int, n: int,
                   orden: str = "probabilidad", desde: date | None = None,
                   hasta: date | None = None) -> dict:
    """Los mensajes crudos de un tópico de un run, con su texto preprocesado.

    `orden`: "probabilidad" da los más típicos del tópico (el score más alto
    de `message_dt`), "azar" una muestra sin sesgo y "recientes" los últimos.
    Los más típicos solos engañan: muestran el centro del tópico y esconden
    lo que tiene adentro de verdad, por eso está la muestra al azar.

    `desde` y `hasta` (los dos días incluidos, en la hora que guarda la base)
    dejan sólo los mensajes de ese rango, y `total` cuenta los del rango: es lo
    que usa la pestaña «En el tiempo» para ver un tópico en un día, una semana o
    un mes.

    El texto limpio es el del pipeline del run (`message_versions`), el que
    vio el modelo; puede faltar si se borró. Devuelve None si el tópico no es
    del run.
    """
    topico = (
        session.query(DynamicTopic.id_dt, Run.id_pp)
        .join(Run, Run.id_r == DynamicTopic.id_r)
        .filter(DynamicTopic.id_dt == id_dt, DynamicTopic.id_r == id_r)
        .one_or_none()
    )
    if topico is None:
        return None
    filtros = [MessageTopic.id_dt == id_dt]
    if desde is not None:
        filtros.append(Message.date_m >= datetime.combine(desde, time.min))
    if hasta is not None:
        # Menor que el día siguiente: entra el último día entero.
        filtros.append(Message.date_m < datetime.combine(hasta + timedelta(days=1), time.min))
    total_q = session.query(func.count(MessageTopic.id_m))
    if desde is not None or hasta is not None:
        total_q = total_q.join(Message, Message.id_m == MessageTopic.id_m)
    total = total_q.filter(*filtros).scalar()
    orden_sql = {
        "probabilidad": (MessageTopic.probability_mdt.desc(), MessageTopic.id_m),
        "azar": (func.rand(),),
        "recientes": (Message.date_m.desc(),),
    }[orden]
    rows = (
        session.query(
            Message.id_m,
            Message.date_m.label("fecha"),
            Message.message_m.label("mensaje"),
            MessageVersion.clean_message_mv.label("mensaje_limpio"),
            MessageTopic.probability_mdt.label("probabilidad"),
            SocialMedia.name_sm.label("red_social"),
            Forum.name_f.label("foro"),
            Thread.name_t.label("hilo"),
        )
        .select_from(MessageTopic)
        .join(Message, Message.id_m == MessageTopic.id_m)
        .join(Thread, Thread.id_t == Message.id_t)
        .join(Forum, Forum.id_f == Thread.id_f)
        .join(SocialMedia, SocialMedia.id_sm == Forum.id_sm)
        .outerjoin(MessageVersion, (MessageVersion.id_m == Message.id_m)
                   & (MessageVersion.id_pp == topico.id_pp))
        .filter(*filtros)
        .order_by(*orden_sql)
        .limit(n)
        .all()
    )
    return {"total": int(total or 0), "mensajes": [r._asdict() for r in rows]}


def topic_shared_threads(session: Session, id_r: int) -> dict:
    """En cuántos hilos aparece cada tópico de un run y cuántos comparte cada
    par: dos tópicos comparten un hilo si los dos tienen al menos un mensaje
    en él.

    Devuelve `{"hilos": {id_dt: n}, "pares": [{"a", "b", "hilos"}]}` con
    todos los pares que comparten al menos uno, sin recortar. La cuenta es
    una multiplicación de matrices hilo × tópico: con cientos de tópicos y
    decenas de miles de hilos, recorrer los pares a mano tarda minutos.
    """
    # Acá adentro y no arriba: db_manager no depende de numpy y lo importan
    # procesos que no lo tienen. La única que llama a esto es la API.
    import numpy as np

    conteo_sq = _message_counts_by_thread_and_topic(id_r)
    rows = session.execute(select(conteo_sq.c.id_t, conteo_sq.c.id_dt)).all()
    topicos = sorted({r.id_dt for r in rows})
    if not topicos:
        return {"hilos": {}, "pares": []}
    columna = {id_dt: i for i, id_dt in enumerate(topicos)}

    por_hilo: dict[int, list[int]] = {}
    for r in rows:
        por_hilo.setdefault(r.id_t, []).append(columna[r.id_dt])
    hilos = np.zeros(len(topicos), dtype=np.int64)
    for cols in por_hilo.values():
        hilos[cols] += 1

    # Sólo los hilos con dos tópicos o más suman a algún par.
    compartidos = [cols for cols in por_hilo.values() if len(cols) > 1]
    juntos = np.zeros((len(topicos), len(topicos)), dtype=np.float64)
    lote = 5000
    for i in range(0, len(compartidos), lote):
        bloque = compartidos[i:i + lote]
        m = np.zeros((len(bloque), len(topicos)), dtype=np.float32)
        for fila, cols in enumerate(bloque):
            m[fila, cols] = 1.0
        juntos += m.T @ m

    a_idx, b_idx = np.nonzero(np.triu(juntos, k=1))
    return {
        "hilos": {topicos[i]: int(hilos[i]) for i in range(len(topicos))},
        "pares": [{"a": topicos[a], "b": topicos[b], "hilos": int(juntos[a, b])}
                  for a, b in zip(a_idx, b_idx)],
    }


# --- Lectura: catálogo y cola ---

def list_evaluation_methods(session: Session):
    """Catálogo de métodos, por id."""
    return session.query(EvaluationMethod).order_by(EvaluationMethod.id_em).all()


def get_evaluation_method(session: Session, id_em: int):
    """Un método por su PK. Devuelve None si no existe."""
    return session.get(EvaluationMethod, id_em)


def list_evaluations(session: Session, id_r: int):
    """Las evaluaciones de un run, con su método cargado."""
    return (
        session.query(Evaluation)
        .options(joinedload(Evaluation.evaluation_method_1))
        .filter(Evaluation.id_r == id_r)
        .order_by(Evaluation.id_em)
        .all()
    )


def list_all_evaluations(session: Session):
    """Todas las evaluaciones de todos los runs, con su método cargado. Para
    las vistas de conjunto (el dashboard): cuántas hay pendientes o en error
    y la comparación de métricas entre runs."""
    return (
        session.query(Evaluation)
        .options(joinedload(Evaluation.evaluation_method_1))
        .order_by(Evaluation.id_r, Evaluation.id_em)
        .all()
    )


def next_evaluation(session: Session):
    """La primera evaluación en READY, o None.

    Orden por (id_r, id_em) y no por llegada: la tabla no guarda cuándo se
    encoló. Con evaluaciones que tardan segundos no cambia nada en la
    práctica.
    """
    return (
        session.query(Evaluation)
        .options(joinedload(Evaluation.evaluation_method_1))
        .filter(Evaluation.status_ev == "READY")
        .order_by(Evaluation.id_r, Evaluation.id_em)
        .first()
    )

# --- Creación ---

def enqueue_evaluation(session: Session, id_r: int, id_em: int,
                       force: bool = False) -> Evaluation:
    """Encola un método sobre un run. No hace commit.

    La PK `(id_r, id_em)` hace que cada método se aplique una sola vez por
    run. Si ya hay una evaluación en ERROR o INTERRUPTED, se vuelve a READY
    (es un reintento) y se borra el resultado del intento anterior. En
    cualquier otro estado se rechaza con ValueError.

    Con `force` también se vuelve a READY una FINISHED, para recalcularla
    cuando cambió el método: su resultado anterior se pierde. Una READY o
    RUNNING se rechaza igual, porque ya está en curso.

    Que el run exista y sea de modelo lo valida quien llama.
    """
    existing = session.get(Evaluation, (id_r, id_em))
    if existing is None:
        nueva = Evaluation(id_r=id_r, id_em=id_em, status_ev="READY")
        session.add(nueva)
        session.flush()
        return nueva
    retryable = ("ERROR", "INTERRUPTED", "FINISHED") if force else ("ERROR", "INTERRUPTED")
    if existing.status_ev not in retryable:
        raise ValueError(
            f"El método ya está aplicado a este run (estado '{existing.status_ev}'); "
            "sólo se puede reintentar uno en ERROR o INTERRUPTED, o recalcular uno FINISHED"
        )
    existing.status_ev = "READY"
    existing.results_ev = None
    session.flush()
    return existing

def enqueue_run_evaluations(session: Session, id_r: int) -> int:
    """Encola todos los métodos del catálogo sobre un run. No hace commit.

    Sólo si el run tiene tópicos guardados: sin tópicos no hay nada que
    evaluar (un run de preprocesamiento, o uno de modelo que no encontró
    corpus) y la evaluación terminaría en ERROR. Por eso el criterio es
    "tiene tópicos" y no "tiene modelo": el día que el import del cluster
    traiga resultados de modelo, esto le aplica sin cambiar nada.

    Los métodos que ya tienen una evaluación para este run se saltean, en
    cualquier estado: esto no reintenta, sólo completa lo que falta.
    Devuelve cuántas encoló.
    """
    has_topics = (
        session.query(DynamicTopic.id_dt).filter(DynamicTopic.id_r == id_r).first()
        is not None
    )
    if not has_topics:
        return 0

    existing = {ev.id_em for ev in session.query(Evaluation).filter(Evaluation.id_r == id_r)}
    enqueued = 0
    for method in list_evaluation_methods(session):
        if method.id_em not in existing:
            enqueue_evaluation(session, id_r, method.id_em)
            enqueued += 1
    return enqueued

# --- Modificación ---

def recover_hung_evaluations(session: Session) -> int:
    """RUNNING -> INTERRUPTED. Mismo criterio que `recuperar_runs_colgados`."""
    return (
        session.query(Evaluation)
        .filter(Evaluation.status_ev == "RUNNING")
        .update({Evaluation.status_ev: "INTERRUPTED"}, synchronize_session=False)
    )


def start_evaluation(session: Session, id_r: int, id_em: int) -> None:
    """Toma la evaluación: RUNNING también funciona como lock."""
    (
        session.query(Evaluation)
        .filter(Evaluation.id_r == id_r, Evaluation.id_em == id_em)
        .update({Evaluation.status_ev: "RUNNING"}, synchronize_session=False)
    )


def close_evaluation(session: Session, id_r: int, id_em: int,
                     status: str, results: dict | None) -> None:
    """Cierra la evaluación con su estado y su resultado (o el error)."""
    (
        session.query(Evaluation)
        .filter(Evaluation.id_r == id_r, Evaluation.id_em == id_em)
        .update({Evaluation.status_ev: status, Evaluation.results_ev: results},
                synchronize_session=False)
    )


# ============================================================
# IMPORTED RUN
# ============================================================

# Compartir un run entre bases. De un lado se arma su ficha (con qué se hizo y
# qué dieron sus evaluaciones); del otro se guarda en `imported_run`, que no
# depende de nada de la base que importa. Las claves de la ficha son los
# nombres de las columnas de donde sale cada dato. Ver "Compartir un run" en el
# README de `lib/evaluation`.

# Se sube cuando cambie la forma de la ficha, para poder leer las ya guardadas.
FICHA_VERSION = 1


class FichaConflict(ValueError):
    """La ficha está bien formada, pero esta base no la puede recibir."""


class MissingMethods(FichaConflict):
    """La ficha trae evaluaciones de métodos que no están en el catálogo."""


def _iso(moment: datetime | None) -> str | None:
    return moment.isoformat(sep=" ", timespec="seconds") if moment else None


# --- Lectura: la ficha de un run propio ---

def run_sources(session: Session, run: Run) -> list[dict] | None:
    """Las fuentes de un run con nombres: por cada red, qué foros entraron y
    cuántos tiene. None si el run no filtra por foro (entraron todos).

    `[{"name_sm", "forums": [name_f, ...], "total"}, ...]`, con todas las redes
    que tienen foros, también las que quedaron afuera enteras: que una red no
    entró es parte de lo que hay que poder leer.

    Va en la ficha porque `params_r["foros"]` son `id_f`, que en la base de
    quien la importa no significan nada.
    """
    foros = run_forum_filter(run)["foros"]
    if foros is None:
        return None
    incluidos = set(foros)
    filas = (
        session.query(SocialMedia.id_sm, SocialMedia.name_sm, Forum.id_f, Forum.name_f)
        .join(Forum, Forum.id_sm == SocialMedia.id_sm)
        .order_by(SocialMedia.name_sm, Forum.name_f)
        .all()
    )
    redes: dict[int, dict] = {}
    for id_sm, name_sm, id_f, name_f in filas:
        red = redes.setdefault(id_sm, {"name_sm": name_sm, "forums": [], "total": 0})
        red["total"] += 1
        if id_f in incluidos:
            red["forums"].append(name_f)
    return list(redes.values())


def _run_setup(session: Session, run: Run) -> dict:
    """Con qué se corrió un run: sus datos, sus fuentes, su snapshot y su
    pipeline."""
    snapshot = run.snapshot_1
    pipeline, steps = obtener_pipeline_con_pasos(session, run.id_pp)
    return {
        "run": {
            "id_r": run.id_r,
            "date_r": _iso(run.date_r),
            "desc_r": run.desc_r,
            "is_training_r": bool(run.is_training_r),
            "topic_qtty_r": run.topic_qtty_r,
            "params_r": run.params_r,
        },
        # None: no se filtró por foro.
        "sources": run_sources(session, run),
        # None: el run corrió contra todo lo que había en la base.
        "snapshot": snapshot and {
            "name_ss": snapshot.name_ss,
            "desc_ss": snapshot.desc_ss,
            "max_id_m_ss": snapshot.max_id_m_ss,
            "msg_qtty_ss": snapshot.msg_qtty_ss,
            "date_ss": _iso(snapshot.date_ss),
        },
        "pipeline": {
            "name_pp": pipeline.name_pp,
            "desc_pp": pipeline.desc_pp,
            "steps": [
                {"order_ps": s.order_ps, "name_p": s.name_p,
                 "version_p": s.version_p, "params_p": s.params_p}
                for s in steps
            ],
        },
    }


def run_ficha(session: Session, id_r: int) -> dict:
    """La ficha de un run de modelo terminado, lista para pasarle a otro.

    Lleva sus propios tópicos porque los resultados los nombran por `id_dt`
    (las claves de `per_topic`, y a veces dentro de `detail`), y esos ids sólo
    existen en esta base. Los `results_ev` viajan sin tocar.

    Sólo entran las evaluaciones terminadas y sin error; el resto se lista en
    `skipped_evaluations`. Si el run es de inferencia, `training_run` dice con
    qué se entrenó la instancia.

    El autor es el del run; si no tiene (los anteriores a que se registrara),
    el `USUARIO` del .env de quien exporta.

    LookupError si el run no existe, ValueError si no se puede exportar.
    """
    run = obtener_run(session, id_r)
    if run is None:
        raise LookupError(f"Run {id_r} no encontrado")
    if run.id_mi is None or run.status_r != "FINISHED":
        raise ValueError("Sólo se exporta la ficha de un run de modelo en estado FINISHED")
    if run.date_r is None:
        raise ValueError(f"El run {id_r} no tiene fecha (`date_r`), que es parte de su identidad al importarlo")

    author = run.user_1.name_u if run.user_1 else local_user_name()
    if author is None:
        raise ValueError(
            f"El run {id_r} no tiene autor y no hay `USUARIO` en el .env: "
            "configuralo para poder exportar"
        )

    evaluations, skipped = [], []
    for ev in list_evaluations(session, id_r):
        name_em = ev.evaluation_method_1.name_em
        if ev.status_ev == "FINISHED" and ev.results_ev and "error" not in ev.results_ev:
            evaluations.append({"name_em": name_em, "results_ev": ev.results_ev})
        else:
            skipped.append({"name_em": name_em, "status_ev": ev.status_ev})
    if not evaluations:
        raise ValueError(f"El run {id_r} no tiene ninguna evaluación terminada para exportar")

    instance = run.model_instance_1
    model = instance.model_1
    training = instance.training_run_1
    topics = (
        session.query(DynamicTopic)
        .filter(DynamicTopic.id_r == id_r)
        .order_by(DynamicTopic.topic_idx_dt)
        .all()
    )

    return {
        "version": FICHA_VERSION,
        "author": author,
        "exported": datetime.now().astimezone().isoformat(timespec="seconds"),
        **_run_setup(session, run),
        "model": {
            "name_mdl": model.name_mdl,
            "desc_mdl": model.desc_mdl,
            "trainable_mdl": bool(model.trainable_mdl),
            "params_mdl": model.params_mdl,
        },
        "model_instance": {
            "name_mi": instance.name_mi,
            "params_mi": instance.params_mi,
        },
        "training_run": (
            _run_setup(session, training)
            if training is not None and training.id_r != run.id_r else None
        ),
        "topics": [
            {"id_dt": t.id_dt, "topic_idx_dt": t.topic_idx_dt, "name_dt": t.name_dt,
             "description_dt": t.description_dt,
             "keywords_dt": t.keywords_dt, "is_outlier_dt": bool(t.is_outlier_dt)}
            for t in topics
        ],
        "evaluations": evaluations,
        "skipped_evaluations": skipped,
    }


# --- Lectura: runs importados ---

def list_imported_runs(session: Session):
    """Los runs importados, del más nuevo al más viejo. Sin la ficha: pesa
    decenas de KB por fila y el listado no la usa."""
    return (
        session.query(ImportedRun)
        .options(defer(ImportedRun.ficha_ir))
        .order_by(ImportedRun.id_ir.desc())
        .all()
    )


def get_imported_run(session: Session, id_ir: int):
    """Un run importado, con su ficha. Devuelve None si no existe."""
    return session.get(ImportedRun, id_ir)


# --- Creación ---

def _validate_ficha(ficha) -> datetime:
    """Revisa lo mínimo que hace falta para guardar y mostrar una ficha, y
    devuelve la fecha del run original. El resto de la metadata es libre."""
    if not isinstance(ficha, dict):
        raise ValueError("La ficha no es un objeto JSON")
    if ficha.get("version") != FICHA_VERSION:
        raise ValueError(
            f"Versión de ficha {ficha.get('version')!r} no soportada "
            f"(esta base lee la {FICHA_VERSION})"
        )

    author = ficha.get("author")
    limit = ImportedRun.author_ir.type.length
    if not isinstance(author, str) or not 0 < len(author.strip()) <= limit:
        raise ValueError(f"La ficha no trae un autor válido (`author`, hasta {limit} caracteres)")

    run = ficha.get("run")
    # `bool` es subclase de `int`: un `true` pasaría por id.
    if not isinstance(run, dict) or type(run.get("id_r")) is not int:
        raise ValueError("La ficha no trae el run de origen (`run.id_r`)")
    try:
        origin_date = datetime.fromisoformat(run.get("date_r"))
    except (TypeError, ValueError):
        raise ValueError("La ficha no trae una fecha de run válida (`run.date_r`)") from None
    if origin_date.tzinfo is not None:
        origin_date = origin_date.astimezone().replace(tzinfo=None)

    evaluations = ficha.get("evaluations")
    if not isinstance(evaluations, list) or not evaluations:
        raise ValueError("La ficha no trae evaluaciones (`evaluations`)")
    for ev in evaluations:
        if (not isinstance(ev, dict) or not isinstance(ev.get("name_em"), str)
                or not isinstance(ev.get("results_ev"), dict)):
            raise ValueError("Cada evaluación de la ficha tiene que traer `name_em` y `results_ev`")
    return origin_date


def _snapshot_warnings(session: Session, snapshot) -> list[str]:
    """Si el corpus del run importado es el de esta base. Compara por nombre y
    cantidad de mensajes, no por `id_ss` ni `max_id_m_ss`: dos bases pueden
    haber numerado distinto el mismo corte."""
    if not isinstance(snapshot, dict) or not snapshot.get("name_ss"):
        return ["El run se corrió sin snapshot: no hay forma de saber si su corpus es el mismo que el tuyo."]

    name_ss, msg_qtty_ss = snapshot["name_ss"], snapshot.get("msg_qtty_ss")
    local = session.query(Snapshot).filter(Snapshot.name_ss == name_ss).all()
    if not local:
        return [
            f"No tenés un snapshot llamado '{name_ss}': las métricas de este run "
            "no son comparables con las de los tuyos."
        ]
    if not any(s.msg_qtty_ss == msg_qtty_ss for s in local):
        return [
            f"Tu snapshot '{name_ss}' tiene {local[0].msg_qtty_ss} mensajes y el del "
            f"run importado {msg_qtty_ss}: no es el mismo corpus."
        ]
    return []


def import_run_ficha(session: Session, ficha: dict) -> tuple[ImportedRun, bool, list[str]]:
    """Guarda la ficha de un run de otra base. No hace commit.

    Devuelve la fila, si se creó (False: ya estaba y se pisó) y los avisos
    sobre el snapshot, que informan pero no impiden importar.

    La identidad es (autor, `id_r` de origen, fecha del run): reimportar la
    misma ficha, o una más nueva del mismo run, actualiza la fila.

    ValueError si la ficha está mal formada. FichaConflict si es de un run de
    esta misma base, y MissingMethods si trae métodos que no están en
    `evaluation_method`: se rechaza entera, hasta que el catálogo esté al día.
    """
    origin_date = _validate_ficha(ficha)
    author = ficha["author"].strip()
    origin_id_r = ficha["run"]["id_r"]

    known = {m.name_em for m in list_evaluation_methods(session)}
    missing = sorted({ev["name_em"] for ev in ficha["evaluations"]} - known)
    if missing:
        raise MissingMethods(
            "A tu catálogo `evaluation_method` le faltan métodos que trae la ficha: "
            f"{', '.join(missing)}. Dalos de alta (ver el README de lib/evaluation) "
            "y volvé a importar."
        )

    own = session.get(Run, origin_id_r)
    if own is not None and own.date_r == origin_date:
        raise FichaConflict(
            f"La ficha es del run {origin_id_r} de esta misma base: ya lo tenés, no se importa"
        )

    row = (
        session.query(ImportedRun)
        .filter(
            ImportedRun.author_ir == author,
            ImportedRun.origin_id_r_ir == origin_id_r,
            ImportedRun.origin_date_ir == origin_date,
        )
        .one_or_none()
    )
    created = row is None
    if created:
        row = ImportedRun(author_ir=author, origin_id_r_ir=origin_id_r, origin_date_ir=origin_date)
        session.add(row)

    model = ficha.get("model")
    name_mdl = model.get("name_mdl") if isinstance(model, dict) else None
    desc_r = ficha["run"].get("desc_r")
    row.model_ir = name_mdl[:ImportedRun.model_ir.type.length] if isinstance(name_mdl, str) else None
    row.desc_ir = desc_r[:ImportedRun.desc_ir.type.length] if isinstance(desc_r, str) else None
    row.date_ir = func.now()  # el reloj de la base, no el del contenedor
    row.ficha_ir = ficha
    session.flush()  # id_ir queda disponible sin commit
    return row, created, _snapshot_warnings(session, ficha.get("snapshot"))


# --- Borrado ---

def delete_imported_run(session: Session, id_ir: int) -> None:
    """Borra un run importado. No hace commit. Es una copia: el original sigue
    en la base de su autor y se puede volver a importar.

    LookupError si no existe.
    """
    row = session.get(ImportedRun, id_ir)
    if row is None:
        raise LookupError(f"Run importado {id_ir} no encontrado")
    session.delete(row)
    session.flush()


# ============================================================
# GENERAL — resúmenes que cruzan varias tablas
# ============================================================

def contar_registros(session: Session):
    """Resumen general: total de filas por tabla clave. Para op_resumen()."""
    return {
        "forum": session.query(func.count(Forum.id_f)).scalar(),
        "thread": session.query(func.count(Thread.id_t)).scalar(),
        "messages": session.query(func.count(Message.id_m)).scalar(),
        "dynamic_topics": session.query(func.count(DynamicTopic.id_dt)).scalar(),
        # Sale del índice `ix_messages_language_m`, no recorre la tabla.
        "messages_without_language": contar_mensajes_sin_idioma(session),
    }


def diagnostico(session: Session) -> dict:
    """Foto del estado de la base, para mirar después de una parada.

    Foto y no veredicto: de cuatro chequeos que probamos contra datos reales,
    tres daban falsas alarmas. Queda uno solo, y el resto son números para
    comparar contra el reporte anterior. Tarda cerca de un minuto.
    """
    foros_sin_threads = (
        session.query(func.count(Forum.id_f))
        .filter(~Forum.thread_n.any())
        .scalar()
    )

    ultimo_por_foro = (
        session.query(Forum.name_f, func.max(Message.date_m))
        .join(Thread, Thread.id_f == Forum.id_f)
        .join(Message, Message.id_t == Thread.id_t)
        .group_by(Forum.id_f, Forum.name_f)
        .all()
    )

    return {
        "conteos": {
            "mensajes": session.query(func.count(Message.id_m)).scalar(),
            "threads": session.query(func.count(Thread.id_t)).scalar(),
            "foros": session.query(func.count(Forum.id_f)).scalar(),
            "message_versions": session.query(func.count(MessageVersion.id_m)).scalar(),
        },
        "ultimo_mensaje_por_foro": {
            nombre: fecha.isoformat() if fecha else None
            for nombre, fecha in ultimo_por_foro
        },
        "chequeos": {
            "foros_sin_threads": {
                "estado": "OK" if foros_sin_threads == 0 else "FALLA",
                "valor": foros_sin_threads,
            },
        },
    }