"""Hilos (`thread`) y qué hay que releer de cada uno."""

from datetime import datetime

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from ..models import Forum, Message, Thread
from .config import _OFFSET_UY, _valor_config, ventana_del_corpus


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
