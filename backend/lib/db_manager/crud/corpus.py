"""Lo que usa `corpus_io` para mover el corpus entre bases."""

from sqlalchemy import cast, func
from sqlalchemy.dialects.mysql import DOUBLE as MYSQL_DOUBLE, insert as mysql_insert
from sqlalchemy.orm import Session

from ..models import Message, Snapshot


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
