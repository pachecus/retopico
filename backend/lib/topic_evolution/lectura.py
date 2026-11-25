"""
Leer ventanas de la base
========================
Arma las `Ventana` de la librería a partir de runs ya corridos. Es de solo
lectura: usa `crud.topics_of_run` y `crud.topic_assignments`, las mismas
funciones con las que el orquestador arma la entrada de las evaluaciones, y no
escribe nada.

Es lo único de esta librería que conoce la base: el resto trabaja sobre tipos en
memoria. Por eso `crud` se importa acá adentro y no al tope del paquete.

Lo leído de un run terminado queda en memoria para el análisis siguiente: ver
`cache`.
"""

from __future__ import annotations

from collections import defaultdict
from pathlib import Path
from typing import Any, Sequence

import numpy as np

from ..dominio import params_run
from . import cache
from .tipos import TopicoVentana, Ventana

# Lo que agrega `crud.guardar_topicos` cuando las palabras no entran en el nombre.
_MARCA_DE_CORTE = "..."


def palabras_de(name_dt: str | None, keywords_dt: list | None) -> dict[str, float]:
    """`{palabra: peso}` en minúsculas y normalizado a suma 1.

    Sale de `keywords_dt` (`[[palabra, peso], ...]`). Los tópicos guardados antes
    de que existiera esa columna sólo tienen sus palabras en el nombre, separadas
    por ", ": en ese caso el peso es el inverso del lugar que ocupan, y una
    última palabra cortada por el límite de largo se descarta. Si alguna palabra
    de `keywords_dt` no trae un peso usable, se usan los lugares para todas.
    """
    pares: list[tuple[str, float | None]] = []
    for par in keywords_dt or []:
        if par and str(par[0]).strip():
            peso = par[1] if len(par) > 1 and isinstance(par[1], (int, float)) and not isinstance(par[1], bool) else None
            pares.append((str(par[0]).strip().lower(), float(peso) if peso is not None and peso > 0 else None))

    if not pares and name_dt:
        nombres = [p.strip() for p in name_dt.split(", ")]
        if nombres and nombres[-1].endswith(_MARCA_DE_CORTE):
            nombres = nombres[:-1]
        pares = [(p.lower(), None) for p in nombres if p]

    if not pares:
        return {}
    if any(peso is None for _, peso in pares):
        pares = [(palabra, 1.0 / (lugar + 1)) for lugar, (palabra, _) in enumerate(pares)]

    palabras: dict[str, float] = {}
    for palabra, peso in pares:
        palabras[palabra] = max(palabras.get(palabra, 0.0), peso)  # repetida: gana la mayor
    total = sum(palabras.values())
    return {palabra: peso / total for palabra, peso in palabras.items()}


def _etiqueta(run: Any) -> str:
    params = params_run.params_de(run)
    desde, hasta = params_run.fecha_inicio(params), params_run.fecha_fin(params)
    if desde and hasta:
        return desde if desde == hasta else f"{desde} a {hasta}"
    return f"run {run.id_r}"


def leer_ventana(session, id_r: int, con_mensajes: bool = True) -> Ventana:
    """La ventana de un run: sus tópicos y, si `con_mensajes`, los mensajes de cada uno.

    Raises:
        LookupError: Si el run no existe o no tiene tópicos guardados.
    """
    return _leer_ventana_y_clave(session, id_r, con_mensajes)[0]


def _leer_ventana_y_clave(session, id_r: int, con_mensajes: bool):
    """`leer_ventana`, y la clave con la que quedó guardada (None si no se guarda)."""
    from lib.db_manager import crud

    run = crud.obtener_run(session, id_r)
    if run is None:
        raise LookupError(f"El run {id_r} no existe.")
    clave = cache.clave_de(session, run, con_mensajes)
    if clave is not None and (guardada := cache.VENTANAS.tomar(clave)) is not None:
        return cache.copia_de_ventana(guardada), clave
    ventana = _armar_ventana(session, run, con_mensajes)
    if clave is not None:
        cache.VENTANAS.poner(clave, cache.copia_de_ventana(ventana))
    return ventana, clave


def _armar_ventana(session, run, con_mensajes: bool) -> Ventana:
    from lib.db_manager import crud

    id_r = run.id_r
    filas = crud.topics_of_run(session, id_r)
    if not filas:
        raise LookupError(f"El run {id_r} no tiene tópicos guardados: no terminó o no es de un modelo.")

    mensajes: dict[int, set[int]] = defaultdict(set)
    if con_mensajes:
        for id_m, id_dt in crud.topic_assignments(session, id_r).items():
            mensajes[id_dt].add(id_m)

    topicos = [
        TopicoVentana(
            id_dt=fila.id_dt,
            nombre=fila.name_dt or "",
            palabras=palabras_de(fila.name_dt, fila.keywords_dt),
            mensajes=frozenset(mensajes.get(fila.id_dt, ())),
            es_outlier=bool(fila.is_outlier_dt),
        )
        for fila in filas
    ]
    params = params_run.params_de(run)
    instancia = run.model_instance_1
    meta = {
        "desde": params_run.fecha_inicio(params),
        "hasta": params_run.fecha_fin(params),
        "instancia": instancia.name_mi if instancia else None,
        "id_mi": run.id_mi,
        "modelo": instancia.model_1.name_mdl if instancia and instancia.model_1 else None,
        "id_mdl": instancia.id_mdl if instancia else None,
        "params_mi": instancia.params_mi if instancia else None,
    }
    return Ventana(id_r=id_r, etiqueta=_etiqueta(run), topicos=topicos, meta=meta)


def leer_serie(session, ids_r: Sequence[int], con_mensajes: bool = True) -> list[Ventana]:
    """Las ventanas de varios runs, de la más vieja a la más nueva.

    El orden sale de la fecha de inicio de cada run; si alguno no la tiene, se
    respeta el orden en que se pasaron.
    """
    return _leer_serie_y_claves(session, ids_r, con_mensajes)[0]


def _leer_serie_y_claves(session, ids_r: Sequence[int], con_mensajes: bool = True):
    """`leer_serie`, y la clave de cada run (`{id_r: clave}`) para lo que se lea después."""
    from lib.db_manager import crud

    leidas = [_leer_ventana_y_clave(session, id_r, con_mensajes) for id_r in ids_r]
    ventanas = [v for v, _ in leidas]
    claves = {v.id_r: clave for v, clave in leidas}
    inicios = [params_run.fecha_inicio(params_run.params_de(crud.obtener_run(session, v.id_r))) for v in ventanas]
    if all(inicios):
        ventanas = [v for _, _, v in sorted(zip(inicios, range(len(ventanas)), ventanas), key=lambda x: x[:2])]
    return ventanas, claves


def fuentes_de_run(session, id_r: int, clave) -> list[dict]:
    """`crud.topic_counts_by_source` del run, guardado con la misma clave que su ventana."""
    from lib.db_manager import crud

    if clave is not None and (guardadas := cache.FUENTES.tomar(clave)) is not None:
        return cache.copia_de_fuentes(guardadas)
    filas = crud.topic_counts_by_source(session, id_r)
    if clave is not None:
        cache.FUENTES.poner(clave, cache.copia_de_fuentes(filas))
    return filas


def con_centroides(ventana: Ventana, ids: np.ndarray, matriz: np.ndarray) -> Ventana:
    """Le calcula a cada tópico el centroide de los embeddings de sus mensajes.

    Args:
        ids: Id de mensaje de cada fila de `matriz` (`Embeddings.ids`).
        matriz: `(n, dim)` (`Embeddings.emb`).

    Un tópico sin ningún mensaje con embedding queda sin centroide. Cambia la
    ventana en el lugar y la devuelve.
    """
    fila_de = {int(id_m): fila for fila, id_m in enumerate(ids)}
    for topico in ventana.topicos:
        if topico.es_outlier:
            continue
        filas = [fila_de[m] for m in topico.mensajes if m in fila_de]
        if filas:
            topico.centroide = np.asarray(matriz[sorted(filas)], dtype=np.float64).mean(axis=0)
    return ventana


# Las listas que usa el pipeline (lib/preprocessing/hardware). La carpeta no se
# versiona: la baja el setup.
HARDWARE = Path(__file__).resolve().parents[1] / "preprocessing" / "hardware"
STOPWORDS_POR_DEFECTO = ("spanish.txt", "english.txt", "spanish_redes.txt")


def cargar_stopwords(nombres: Sequence[str] = STOPWORDS_POR_DEFECTO) -> tuple[set[str], list[str]]:
    """Las stopwords de las listas de `lib/preprocessing/hardware`.

    Returns:
        `(palabras, faltantes)`: las palabras en minúsculas y los nombres de las
        listas que no se encontraron. Una lista que falta no corta nada: el que
        llama decide si avisar.
    """
    palabras: set[str] = set()
    faltantes: list[str] = []
    for nombre in nombres:
        archivo = HARDWARE / Path(nombre).name
        if not archivo.is_file():
            faltantes.append(nombre)
            continue
        palabras.update(
            linea.strip().lower() for linea in archivo.read_text(encoding="utf-8").splitlines() if linea.strip()
        )
    return palabras, faltantes


def directorio_de_embeddings(raiz: str | Path, id_r: int) -> Path:
    """Dónde deja el orquestador local los embeddings de un run."""
    return Path(raiz) / "embeddings" / f"run_{id_r}"
