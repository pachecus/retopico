"""Foros, canales y subreddits (`forum`)."""

from datetime import datetime

from sqlalchemy import func
from sqlalchemy.orm import Session

from ..models import Forum, Message, SocialMedia, Thread
from .config import ventana_cambiada_en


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
