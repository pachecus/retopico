"""
Almacén de embeddings en archivos `.npy`
========================================
Propósito:
----------
Calcular los embeddings de un conjunto de textos y dejarlos en disco, de forma que
se puedan **retomar** si el proceso se corta (un nodo `besteffort` puede ser
desalojado) y **reutilizar** en otra corrida en lugar de volver a calcularlos.

Los embeddings no van en la base: con millones de mensajes ocuparían decenas de GB
como JSON. Son un artefacto de la ejecución del modelo, asociado al modelo de
embeddings que los generó y al texto que se embebió.

Qué queda en el directorio:
---------------------------
    ids.npy        `int64`, un identificador por fila (el `id_m` del mensaje)
    emb.npy        `float32`, `(n, dim)`. Se escribe mapeado a disco, por chunks
    meta.json      qué se calculó y con qué (modelo de embeddings, dimensión...)
    progress.json  cuántas filas están hechas. Desaparece al terminar

Los `ids` se guardan y se comparan siempre: **la alineación es por id, no por
posición**, porque los `id_m` de la base tienen huecos. Se compara también una
huella de los textos: los mismos ids con otro texto (otro pipeline, otra columna)
son otro cálculo.

Cómo se retoma:
---------------
El progreso avanza recién después de vaciar a disco las filas del chunk, así que
un corte deja como mucho un chunk para rehacer, nunca una fila a medias marcada
como hecha. Al relanzar con los mismos textos, los mismos ids y el mismo modelo se
sigue desde donde quedó; si algo de eso cambió se niega en lugar de mezclar
vectores de dos cálculos distintos.

Esta librería no importa nada de la base de datos.
"""

from __future__ import annotations

import hashlib
import json
import os
import socket
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Protocol, Sequence

import numpy as np

NOMBRE_IDS = "ids.npy"
NOMBRE_EMB = "emb.npy"
NOMBRE_META = "meta.json"
NOMBRE_PROGRESO = "progress.json"

FORMATO = 1

# Cuánto se escribe a disco de una vez, en filas. Es también el máximo que se
# rehace tras un corte. El encoder reparte esto en sus propios lotes.
TAMANO_CHUNK_DEFAULT = 2048

# Cada cuánto, como mucho, se deja una línea de progreso en el log.
LOG_CADA_SEGUNDOS = 30.0


class ErrorDeEmbeddings(Exception):
    """Los embeddings de un directorio no se pueden crear, retomar o usar."""


class Encoder(Protocol):
    """Lo que hace falta para calcular embeddings. `SentenceTransformerEncoder` es
    la implementación real; las pruebas usan una de mentira."""

    nombre: str
    dim: int

    def encode(self, textos: Sequence[str]) -> np.ndarray:
        """Devuelve un arreglo `(len(textos), dim)`."""

    def describir(self) -> dict[str, Any]:
        """Datos que identifican el cálculo: `nombre`, `dim`, `normalizar`,
        `max_seq_length` y, opcionalmente, `versiones`."""


@dataclass(frozen=True)
class Embeddings:
    """Embeddings ya calculados, listos para usar.

    Attributes:
        ids: Un identificador por fila.
        emb: `(n, dim)`, `float32`. Puede estar mapeado a disco.
        meta: El contenido de `meta.json`.
    """

    ids: np.ndarray
    emb: np.ndarray
    meta: dict[str, Any]


class _SinLog:
    def info(self, _event: str, **_campos: Any) -> None: ...      # noqa: E704
    def warning(self, _event: str, **_campos: Any) -> None: ...    # noqa: E704
    def error(self, _event: str, **_campos: Any) -> None: ...      # noqa: E704


# Lo que identifica un cálculo. Las versiones de las librerías no entran: cambiar
# de entorno no invalida los vectores, aunque se avise.
_CLAVES_DE_IDENTIDAD = ("nombre", "dim", "normalizar", "max_seq_length", "largos")


def _identidad(descripcion: dict[str, Any]) -> dict[str, Any]:
    return {k: descripcion.get(k) for k in _CLAVES_DE_IDENTIDAD}


def _escribir_json(ruta: Path, datos: dict[str, Any]) -> None:
    """Escribe en un archivo temporal y lo renombra: un corte a mitad de la
    escritura nunca deja un JSON a medias."""
    temporal = ruta.with_name(ruta.name + ".tmp")
    temporal.write_text(json.dumps(datos, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(temporal, ruta)


def _leer_json(ruta: Path) -> dict[str, Any] | None:
    if not ruta.exists():
        return None
    try:
        return json.loads(ruta.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        raise ErrorDeEmbeddings(f"{ruta} no es un JSON válido: {e}") from e


def huella_de_textos(textos: Sequence[str]) -> str:
    """SHA-256 de los textos, en orden. Identifica qué se embebió: los mismos ids con
    otro texto (otro pipeline de preprocesamiento) no son el mismo cálculo."""
    h = hashlib.sha256()
    for texto in textos:
        h.update(texto.encode("utf-8", errors="surrogatepass"))
        h.update(b"\x00")
    return h.hexdigest()


def directorio_compartido(
    base: str | Path,
    modelo: str,
    ids: Sequence[int],
    textos: Sequence[str],
    *,
    normalizar: bool = False,
    max_seq_length: int | None = None,
    largos: str = "cortar",
) -> Path:
    """El directorio dentro de `base` para el cálculo de `modelo` sobre estos textos.

    Dos runs que embeben los mismos textos con los mismos ids y la misma
    configuración (las combinaciones de una grilla, que comparten corpus y pipeline)
    caen en el mismo directorio y calculan una sola vez. El nombre lleva el modelo,
    para que se reconozca a mano, y una huella de todo lo demás. Mismo texto y mismo
    modelo dan el mismo vector: el modelo ve cada texto por separado, y cambiar el
    orden o el tamaño de los lotes mueve los valores en el orden de 1e-7 (medido en
    octubre de 2026).

    Que el directorio coincida no reemplaza la verificación de `generar_embeddings`,
    que sigue comparando ids, huella de textos y modelo antes de reutilizar.
    `largos` entra en la huella: cortar y promediar dan vectores distintos para
    los textos largos.
    """
    h = hashlib.sha256()
    h.update(json.dumps(
        {"modelo": modelo, "normalizar": normalizar, "max_seq_length": max_seq_length,
         "largos": largos},
        sort_keys=True,
    ).encode("utf-8"))
    h.update(np.asarray(ids, dtype=np.int64).tobytes())
    h.update(huella_de_textos(textos).encode("ascii"))
    legible = "".join(c if c.isalnum() or c in "._-" else "-" for c in modelo.replace("/", "--"))
    return Path(base) / f"{legible}_{h.hexdigest()[:16]}"


def _hay_algo(directorio: Path) -> bool:
    return any((directorio / n).exists() for n in (NOMBRE_IDS, NOMBRE_EMB, NOMBRE_META, NOMBRE_PROGRESO))


def _limpiar(directorio: Path) -> None:
    for nombre in (NOMBRE_IDS, NOMBRE_EMB, NOMBRE_META, NOMBRE_PROGRESO):
        (directorio / nombre).unlink(missing_ok=True)


def generar_embeddings(
    textos: Sequence[str],
    ids: Sequence[int],
    directorio: str | Path,
    encoder: Encoder,
    *,
    tamano_chunk: int = TAMANO_CHUNK_DEFAULT,
    sobrescribir: bool = False,
    log: Any = None,
) -> Embeddings:
    """Calcula los embeddings de `textos` y los deja en `directorio`.

    Si el directorio ya tiene un cálculo completo del mismo modelo sobre los mismos
    ids, lo devuelve sin recalcular. Si tiene uno incompleto, lo retoma.

    Args:
        textos: Un texto por documento.
        ids: Un identificador único por documento, en el mismo orden.
        directorio: Dónde se guarda (se crea si no existe).
        encoder: Quien calcula los vectores.
        tamano_chunk: Filas por chunk. Es lo máximo que se rehace tras un corte.
        sobrescribir: Si es verdadero, descarta lo que hubiera en el directorio en
            vez de negarse cuando no coincide.
        log: Un `JobLog`, o `None`.

    Raises:
        ValueError: Si `textos` e `ids` no tienen el mismo largo, están vacíos, o los
            ids se repiten.
        ErrorDeEmbeddings: Si el directorio tiene embeddings de otro cálculo y no se
            pidió sobrescribir, o el encoder devuelve algo con otra forma.
    """
    log = log if log is not None else _SinLog()
    directorio = Path(directorio)
    n = len(textos)

    if n == 0:
        raise ValueError("No hay textos para calcular embeddings.")
    if len(ids) != n:
        raise ValueError(f"Hay {n} textos y {len(ids)} ids: tienen que coincidir.")
    if tamano_chunk < 1:
        raise ValueError("tamano_chunk tiene que ser al menos 1.")
    ids_arr = np.asarray(ids, dtype=np.int64)
    if len(np.unique(ids_arr)) != n:
        raise ValueError("Los ids se repiten: cada documento necesita un id único.")

    huella = huella_de_textos(textos)

    # Reutilizar sin cargar el modelo, que `describir` sí carga.
    sin_cargar = getattr(encoder, "identidad_sin_cargar", None)
    if sin_cargar is not None and directorio.is_dir():
        meta = _leer_json(directorio / NOMBRE_META)
        if meta is not None and meta.get("completo"):
            identidad = {**_identidad(meta.get("encoder", {})), **sin_cargar()}
            if _por_que_no_coincide(directorio, meta, identidad, ids_arr, huella) is None:
                log.info("embeddings_reutilizados", directorio=str(directorio), n=n)
                return cargar_embeddings(directorio)

    descripcion = dict(encoder.describir())
    identidad = _identidad(descripcion)

    directorio.mkdir(parents=True, exist_ok=True)
    meta = _leer_json(directorio / NOMBRE_META)
    progreso = _leer_json(directorio / NOMBRE_PROGRESO)

    datos_completos = (directorio / NOMBRE_IDS).exists() and (directorio / NOMBRE_EMB).exists()
    if _hay_algo(directorio) and (meta is None or (not meta.get("completo") and not datos_completos)):
        # Un cálculo que se cortó antes de quedar armado (sin meta.json, o sin los
        # archivos de datos): no hay nada que retomar ni que proteger. Negarse
        # dejaría el directorio bloqueado hasta que alguien lo borre a mano.
        log.warning("embeddings_reiniciados", directorio=str(directorio),
                    detalle="un cálculo anterior se cortó antes de arrancar; se empieza de cero")
        _limpiar(directorio)
        meta = progreso = None

    hechas = 0
    if _hay_algo(directorio):
        motivo = _por_que_no_coincide(directorio, meta, identidad, ids_arr, huella)
        if motivo is None:
            if meta.get("completo"):
                log.info("embeddings_reutilizados", directorio=str(directorio), n=n)
                return cargar_embeddings(directorio)
            hechas = int((progreso or {}).get("hechas", 0))
            if not 0 <= hechas <= n:
                raise ErrorDeEmbeddings(f"El progreso de {directorio} ({hechas}) no tiene sentido para {n} filas.")
            log.info("embeddings_retomando", directorio=str(directorio), hechas=hechas, total=n)
        elif sobrescribir:
            log.warning("embeddings_sobrescritos", directorio=str(directorio), motivo=motivo)
            _limpiar(directorio)
        else:
            raise ErrorDeEmbeddings(
                f"En {directorio} ya hay embeddings que no corresponden a este cálculo: "
                f"{motivo}. Usar otro directorio, o sobrescribir=True para descartarlos."
            )

    if not (directorio / NOMBRE_EMB).exists():
        hechas = 0
        np.save(directorio / NOMBRE_IDS, ids_arr)
        matriz = np.lib.format.open_memmap(
            directorio / NOMBRE_EMB, mode="w+", dtype=np.float32, shape=(n, int(encoder.dim))
        )
        meta = {
            "formato": FORMATO,
            "completo": False,
            "n": n,
            "dim": int(encoder.dim),
            "dtype": "float32",
            "encoder": descripcion,
            "huella_textos": huella,
            "creado": datetime.now().isoformat(timespec="seconds"),
            "host": socket.gethostname(),
        }
        _escribir_json(directorio / NOMBRE_META, meta)
    else:
        matriz = np.load(directorio / NOMBRE_EMB, mmap_mode="r+")
    _escribir_json(directorio / NOMBRE_PROGRESO, {"hechas": hechas})

    log.info(
        "embeddings_inicio", directorio=str(directorio), total=n, hechas=hechas,
        modelo=descripcion.get("nombre"), dim=int(encoder.dim), tamano_chunk=tamano_chunk,
        host=socket.gethostname(),
    )

    inicio = time.monotonic()
    hechas_al_empezar = hechas
    ultimo_log = inicio
    while hechas < n:
        fin = min(hechas + tamano_chunk, n)
        vectores = np.asarray(encoder.encode(list(textos[hechas:fin])), dtype=np.float32)
        if vectores.shape != (fin - hechas, int(encoder.dim)):
            raise ErrorDeEmbeddings(
                f"El encoder devolvió {vectores.shape} para {fin - hechas} textos; "
                f"se esperaba {(fin - hechas, int(encoder.dim))}."
            )
        if not np.isfinite(vectores).all():
            raise ErrorDeEmbeddings(f"El encoder devolvió valores no finitos entre las filas {hechas} y {fin}.")

        matriz[hechas:fin] = vectores
        # El orden importa: primero los datos a disco, recién después el progreso.
        matriz.flush()
        hechas = fin
        _escribir_json(directorio / NOMBRE_PROGRESO, {"hechas": hechas})

        ahora = time.monotonic()
        if ahora - ultimo_log >= LOG_CADA_SEGUNDOS:
            ultimo_log = ahora
            log.info(
                "embeddings_progreso", hechas=hechas, total=n,
                mensajes_por_segundo=round((hechas - hechas_al_empezar) / max(ahora - inicio, 1e-9), 1),
                host=socket.gethostname(),
            )

    segundos = round(time.monotonic() - inicio, 2)
    matriz.flush()
    del matriz

    meta["completo"] = True
    meta["finalizado"] = datetime.now().isoformat(timespec="seconds")
    meta["segundos"] = segundos
    _escribir_json(directorio / NOMBRE_META, meta)
    (directorio / NOMBRE_PROGRESO).unlink(missing_ok=True)

    log.info(
        "embeddings_completos", total=n, segundos=segundos,
        mensajes_por_segundo=round((n - hechas_al_empezar) / max(segundos, 1e-9), 1),
    )
    return cargar_embeddings(directorio)


def _por_que_no_coincide(
    directorio: Path, meta: dict[str, Any] | None, identidad: dict[str, Any], ids: np.ndarray,
    huella: str,
) -> str | None:
    """Por qué lo que hay en el directorio no es el mismo cálculo, o `None` si lo es."""
    if meta is None:
        return "no hay meta.json"
    if meta.get("formato") != FORMATO:
        return f"formato {meta.get('formato')!r}, se esperaba {FORMATO}"
    guardada = _identidad(meta.get("encoder", {}))
    if guardada != identidad:
        return f"otro modelo o configuración de embeddings ({guardada} en lugar de {identidad})"
    ruta_ids = directorio / NOMBRE_IDS
    if not ruta_ids.exists() or not (directorio / NOMBRE_EMB).exists():
        return "faltan archivos de datos"
    if not np.array_equal(np.load(ruta_ids), ids):
        return "otros ids u otro orden de los documentos"
    if meta.get("huella_textos") != huella:
        return "los mismos ids con otros textos (¿otro pipeline de preprocesamiento?)"
    return None


def cargar_embeddings(directorio: str | Path, *, mmap: bool = True) -> Embeddings:
    """Carga embeddings ya calculados.

    Args:
        directorio: El que se pasó a `generar_embeddings`.
        mmap: Si es verdadero (por defecto), `emb` queda mapeado a disco y no ocupa
            memoria hasta que se lee.

    Raises:
        ErrorDeEmbeddings: Si no hay nada, el cálculo está incompleto o los archivos
            no son consistentes entre sí.
    """
    directorio = Path(directorio)
    meta = _leer_json(directorio / NOMBRE_META)
    if meta is None:
        raise ErrorDeEmbeddings(f"No hay embeddings en {directorio}.")
    if not meta.get("completo"):
        progreso = _leer_json(directorio / NOMBRE_PROGRESO) or {}
        raise ErrorDeEmbeddings(
            f"Los embeddings de {directorio} están incompletos "
            f"({progreso.get('hechas', 0)} de {meta.get('n')}). Hay que retomar el cálculo."
        )

    ids = np.load(directorio / NOMBRE_IDS)
    emb = np.load(directorio / NOMBRE_EMB, mmap_mode="r" if mmap else None)
    if emb.ndim != 2 or emb.shape[0] != len(ids) or emb.shape != (meta["n"], meta["dim"]):
        raise ErrorDeEmbeddings(
            f"Los archivos de {directorio} no son consistentes: ids {ids.shape}, "
            f"emb {emb.shape}, meta ({meta['n']}, {meta['dim']})."
        )
    return Embeddings(ids=ids, emb=emb, meta=meta)


def embeddings_para_ids(embeddings: Embeddings, ids_objetivo: Sequence[int]) -> np.ndarray:
    """Los vectores de `ids_objetivo`, en ese orden.

    Sirve para reutilizar un cálculo en un run que usa solo una parte del corpus (un
    snapshot, un rango de fechas): se piden los ids que el run necesita y se
    devuelve la matriz alineada con sus textos.

    Raises:
        ErrorDeEmbeddings: Si algún id no tiene embedding calculado.
    """
    objetivo = np.asarray(ids_objetivo, dtype=np.int64)
    if np.array_equal(objetivo, embeddings.ids):
        return embeddings.emb  # mismo conjunto y orden: nada que reordenar

    orden = np.argsort(embeddings.ids)
    ordenados = embeddings.ids[orden]
    posicion = np.searchsorted(ordenados, objetivo)
    posicion_valida = np.minimum(posicion, len(ordenados) - 1)
    faltan = ordenados[posicion_valida] != objetivo
    if faltan.any():
        muestra = objetivo[faltan][:5].tolist()
        raise ErrorDeEmbeddings(
            f"{int(faltan.sum())} ids no tienen embedding calculado (por ejemplo {muestra})."
        )
    return np.asarray(embeddings.emb[orden[posicion_valida]])
