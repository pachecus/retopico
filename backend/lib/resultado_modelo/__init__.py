"""
Resultado de un modelo en archivos
==================================
Propósito:
----------
El formato con el que el ejecutor del cluster deja el resultado de un modelo, y
con el que el importador lo lee para cargarlo en la base. Escritor y lector viven
juntos para que no puedan divergir.

    <directorio>/
        manifest.json     qué se corrió, sobre qué, con qué versiones, cuánto tardó
        topics.json       un objeto por tópico (índice, nombre, descripción, palabras, outlier)
        assignments.csv   id,topic_idx,score — un documento por fila

`manifest.json` se escribe **último**: una carpeta sin manifiesto, o con
`"completo": false`, es una corrida que no terminó y no se importa.

Solo usa la librería estándar, a propósito: lo escribe el ejecutor del cluster
(con `lib.nlp_processor`, numpy, torch...) y lo lee la API, cuya imagen no tiene
nada de eso. Por eso vive en su propio paquete y no dentro de `nlp_processor`.
"""

from __future__ import annotations

import csv
import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

FORMATO = 1

NOMBRE_MANIFIESTO = "manifest.json"
NOMBRE_TOPICOS = "topics.json"
NOMBRE_ASIGNACIONES = "assignments.csv"

COLUMNAS_ASIGNACIONES = ("id", "topic_idx", "score")


class ErrorDeSalida(Exception):
    """La carpeta no tiene un resultado completo y consistente."""


@dataclass(frozen=True)
class SalidaModelo:
    """Lo que se lee de una carpeta de resultado.

    Attributes:
        manifiesto: El contenido de `manifest.json`.
        topicos: Formato de `get_topics()`: `topic_id`, `words` (pares palabra,
            peso) y, si vienen, `name`, `description` e `is_outlier`.
        asignaciones: `(id, topic_idx, score)` por documento.
    """

    manifiesto: dict[str, Any]
    topicos: list[dict[str, Any]]
    asignaciones: list[tuple[int, int, float]]


def _escribir_atomico(ruta: Path, texto: str) -> None:
    temporal = ruta.with_name(ruta.name + ".tmp")
    temporal.write_text(texto, encoding="utf-8")
    os.replace(temporal, ruta)


def escribir_salida(
    directorio: str | Path,
    topicos: list[dict[str, Any]],
    ids,
    topic_idx,
    scores,
    manifiesto: dict[str, Any],
) -> Path:
    """Escribe el resultado y, al final, el manifiesto con `"completo": true`.

    `ids`, `topic_idx` y `scores` son secuencias del mismo largo (por ejemplo, los
    campos de un `Asignaciones`). Devuelve la ruta del manifiesto.

    Raises:
        ValueError: Si las asignaciones no tienen el mismo largo o usan un tópico
            que no está en `topicos`.
    """
    directorio = Path(directorio)
    directorio.mkdir(parents=True, exist_ok=True)
    ids, topic_idx, scores = list(ids), list(topic_idx), list(scores)
    if not (len(ids) == len(topic_idx) == len(scores)):
        raise ValueError("ids, topic_idx y scores tienen que tener el mismo largo.")

    declarados = {int(t["topic_id"]) for t in topicos}
    usados = {int(i) for i in topic_idx}
    if usados - declarados:
        raise ValueError(f"Hay asignaciones a tópicos no declarados: {sorted(usados - declarados)}.")

    # Si el manifiesto quedó de una corrida anterior, se saca primero: mientras se
    # escriben los demás archivos, la carpeta no tiene que parecer completa.
    (directorio / NOMBRE_MANIFIESTO).unlink(missing_ok=True)

    topicos_json = [
        {
            "topic_idx": int(t["topic_id"]),
            "name": t.get("name"),
            "description": t.get("description"),
            "keywords": [[str(w), float(p)] for w, p in t.get("words", [])],
            "is_outlier": bool(t.get("is_outlier", False)),
        }
        for t in topicos
    ]
    _escribir_atomico(directorio / NOMBRE_TOPICOS, json.dumps(topicos_json, ensure_ascii=False, indent=2))

    temporal = directorio / (NOMBRE_ASIGNACIONES + ".tmp")
    with temporal.open("w", encoding="utf-8", newline="") as f:
        escritor = csv.writer(f)
        escritor.writerow(COLUMNAS_ASIGNACIONES)
        for i, t, s in zip(ids, topic_idx, scores):
            escritor.writerow((int(i), int(t), repr(float(s))))
    os.replace(temporal, directorio / NOMBRE_ASIGNACIONES)

    manifiesto = {
        **manifiesto,
        "formato": FORMATO,
        "completo": True,
        "documentos": len(ids),
        "topicos": len(topicos_json),
        "outliers": sum(1 for t in topic_idx if int(t) == -1),
    }
    ruta = directorio / NOMBRE_MANIFIESTO
    _escribir_atomico(ruta, json.dumps(manifiesto, ensure_ascii=False, indent=2, default=str))
    return ruta


def leer_salida(directorio: str | Path) -> SalidaModelo:
    """Lee una carpeta escrita por `escribir_salida`.

    Raises:
        ErrorDeSalida: Si falta el manifiesto, la corrida no terminó, el formato no
            es el esperado o los archivos no son consistentes entre sí.
    """
    directorio = Path(directorio)
    ruta_manifiesto = directorio / NOMBRE_MANIFIESTO
    if not ruta_manifiesto.is_file():
        raise ErrorDeSalida(
            f"{directorio} no tiene {NOMBRE_MANIFIESTO}: la corrida no terminó o no es "
            "una carpeta de resultado."
        )
    try:
        manifiesto = json.loads(ruta_manifiesto.read_text(encoding="utf-8"))
    except json.JSONDecodeError as e:
        raise ErrorDeSalida(f"{ruta_manifiesto} no es un JSON válido: {e}") from e
    if manifiesto.get("formato") != FORMATO:
        raise ErrorDeSalida(f"Formato {manifiesto.get('formato')!r}; se esperaba {FORMATO}.")
    if manifiesto.get("completo") is not True:
        raise ErrorDeSalida(f"La corrida de {directorio} no está completa.")

    try:
        crudos = json.loads((directorio / NOMBRE_TOPICOS).read_text(encoding="utf-8"))
        topicos = []
        for t in crudos:
            topico = {
                "topic_id": int(t["topic_idx"]),
                "words": [(str(w), float(p)) for w, p in t.get("keywords", [])],
                "is_outlier": bool(t.get("is_outlier", False)),
            }
            if t.get("name"):
                topico["name"] = t["name"]
            # Opcional: los resultados escritos antes de que existiera no la traen.
            if t.get("description"):
                topico["description"] = t["description"]
            topicos.append(topico)

        with (directorio / NOMBRE_ASIGNACIONES).open(encoding="utf-8", newline="") as f:
            lector = csv.reader(f)
            if tuple(next(lector, ())) != COLUMNAS_ASIGNACIONES:
                raise ErrorDeSalida(f"{NOMBRE_ASIGNACIONES} no tiene el encabezado {COLUMNAS_ASIGNACIONES}.")
            asignaciones = [(int(i), int(t), float(s)) for i, t, s in lector]
    except (OSError, ValueError, KeyError, TypeError) as e:
        raise ErrorDeSalida(f"Los archivos de {directorio} no se pueden leer: {type(e).__name__}: {e}") from e

    if len(asignaciones) != manifiesto.get("documentos"):
        raise ErrorDeSalida(
            f"{NOMBRE_ASIGNACIONES} tiene {len(asignaciones)} filas y el manifiesto dice "
            f"{manifiesto.get('documentos')}."
        )
    declarados = {t["topic_id"] for t in topicos}
    usados = {t for _, t, _ in asignaciones}
    if usados - declarados:
        raise ErrorDeSalida(f"Hay asignaciones a tópicos no declarados: {sorted(usados - declarados)}.")

    return SalidaModelo(manifiesto=manifiesto, topicos=topicos, asignaciones=asignaciones)
