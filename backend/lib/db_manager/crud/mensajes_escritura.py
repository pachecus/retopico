"""Mensajes (`message`): inserción desde los recolectores, reconciliación y borrado."""

import re
from bisect import bisect_right
from collections import Counter
from datetime import datetime
from typing import NamedTuple

from sqlalchemy import case, func, insert, update
from sqlalchemy.orm import Session

from ..models import Message, MessageTopic, MessageVersion, Snapshot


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
