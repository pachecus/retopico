"""Configuración (`config`): la ventana anual de recolección."""

from datetime import datetime, timedelta

from sqlalchemy.orm import Session

from ..models import Config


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
