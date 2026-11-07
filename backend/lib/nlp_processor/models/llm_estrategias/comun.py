"""
Herramientas que comparten las estrategias del modelo LLM
=========================================================
Leer tópicos de una respuesta, limpiarlos, y la asignación de mensajes a una
lista cerrada de tópicos en lotes, con reintento y "Otros".
"""

from __future__ import annotations

import json
import re
from collections import Counter
from typing import TYPE_CHECKING, Any

import numpy as np
from numpy.typing import NDArray

from lib import prompts_llm

if TYPE_CHECKING:
    from ..llm import LLMTopicModel

OTHER_TOPIC_NAME = "Otros"

# Tope de la respuesta de una asignación: cada mensaje ocupa una línea corta
# (`"12": 3,`). Sin él, un modelo que no cierra el JSON sigue escribiendo hasta
# `max_new_tokens`, que está pensado para la consolidación.
ASSIGN_TOKENS_PER_MESSAGE = 12
ASSIGN_TOKENS_BASE = 32


def merge_objects(objects: list[dict]) -> dict:
    """Une varios objetos JSON en uno. Si una clave se repite con listas en
    los dos (ej. dos ``{"topics": [...]}`` seguidos), las listas se concatenan.
    """
    merged: dict = {}
    for obj in objects:
        for key, value in obj.items():
            if isinstance(merged.get(key), list) and isinstance(value, list):
                merged[key] = merged[key] + value
            else:
                merged[key] = value
    return merged


def topics_from(data: Any) -> list | None:
    """La lista de tópicos de una respuesta: ``{"topics": [...]}`` o, si el
    modelo omitió el envoltorio, la lista sola.
    """
    if isinstance(data, dict):
        topics = data.get("topics")
        return topics if isinstance(topics, list) else None
    return data if isinstance(data, list) else None


def clean_topics(topics: list, limit: int | None = None) -> list[dict[str, Any]]:
    """Tópicos con ``name``, ``description`` y ``keywords``, sin repetidos (por
    nombre, sin distinguir mayúsculas) y sin uno llamado "Otros": ese lo agrega
    el modelo siempre al final, y si el LLM propone uno propio quedarían dos.
    """
    final: list[dict[str, Any]] = []
    seen: set[str] = set()
    for topic in topics:
        if not isinstance(topic, dict):
            continue
        name = str(topic.get("name") or "").strip()
        key = name.casefold()
        if not name or key in seen or key == OTHER_TOPIC_NAME.casefold():
            continue
        seen.add(key)
        keywords = topic.get("keywords")
        if not isinstance(keywords, list):
            keywords = []
        final.append({
            "name": name,
            "description": str(topic.get("description") or "").strip(),
            # Sin repetidos y respetando el orden en que las dio el LLM.
            "keywords": list(dict.fromkeys(
                str(k).strip().lower() for k in keywords if str(k).strip()
            )),
        })
    return final if limit is None else final[:limit]


_NUMERO_INICIAL = re.compile(r"^\d+[.)]\s*")
_CUENTA_FINAL = re.compile(r"\s*\(\d+(?: mensajes?)?\)$")


def resolve_reference(text: Any, known: set[str]) -> str | None:
    """La clave de `known` (nombres o títulos en `casefold`) a la que se refiere
    `text`, o None si no se refiere a ninguna.

    El LLM a veces devuelve el nombre tal como se le mostró en la lista: con el
    número del principio (``3. Fútbol``), la cuenta del final (``Fútbol (40
    mensajes)``) o la descripción (``Fútbol: partidos``). Si no hay coincidencia
    exacta, se prueba sin eso.
    """
    base = " ".join(str(text or "").split()).casefold()
    if base in known:
        return base
    sin_cuenta = _CUENTA_FINAL.sub("", base)
    sin_numero = _NUMERO_INICIAL.sub("", sin_cuenta)
    sin_descripcion = _CUENTA_FINAL.sub("", sin_numero.partition(":")[0].strip())
    for variante in (sin_cuenta, sin_numero, sin_descripcion):
        if variante in known:
            return variante
    return None


def textual_keywords(keywords: Any, text: str) -> tuple[list[str], int]:
    """Las palabras clave de `keywords` que aparecen tal cual en `text` (sin
    distinguir mayúsculas y como palabra completa, así "paro" no entra por
    "disparo"), sin repetidos, y cuántas se descartaron por no aparecer.

    Una expresión de varias palabras ("frente amplio") cuenta si aparece con
    esas palabras seguidas. No se corrige nada: "jubilación" no entra si el
    mensaje dice "jubilacion".
    """
    if not isinstance(keywords, list):
        return [], 0
    haystack = " ".join(text.split()).lower()
    kept: list[str] = []
    discarded = 0
    for keyword in keywords:
        word = " ".join(str(keyword).split()).lower()
        if not word or word in kept:
            continue
        if re.search(rf"(?<!\w){re.escape(word)}(?!\w)", haystack):
            kept.append(word)
        else:
            discarded += 1
    return kept, discarded


def set_keywords(topic: dict[str, Any], counts: Counter) -> None:
    """Pone en `topic` las palabras de `counts`, de la más a la menos repetida,
    con su cuenta como peso (`keyword_weights`, en el mismo orden). Que el tópico
    tenga pesos es la marca de que sus palabras salieron de los mensajes y no
    las escribió el LLM."""
    ranked = counts.most_common()
    topic["keywords"] = [word for word, _ in ranked]
    topic["keyword_weights"] = [float(count) for _, count in ranked]


# Cuántas palabras clave de cada tópico se le muestran al LLM al asignar, con
# `{topicos_con_palabras}` o `{topicos_solo_palabras}`.
KEYWORDS_IN_PROMPT = 10


def numbered_topics(
    topics: list[dict[str, Any]], keywords: bool = False, description: bool = True,
) -> str:
    """Los tópicos numerados desde 1, como los ve el LLM al asignar.

    Por defecto ``3. Nombre: descripción``. Con `keywords` se agregan sus
    palabras clave al final (``(palabras: a, b, c)``) y sin `description` queda
    solo el nombre con las palabras. Un tópico sin palabras clave se muestra con
    su descripción, para que no quede sin nada que lo explique.
    """
    lines = []
    for i, t in enumerate(topics, start=1):
        words = ", ".join(t.get("keywords", [])[:KEYWORDS_IN_PROMPT]) if keywords else ""
        if not words:
            lines.append(f"{i}. {t['name']}: {t['description']}")
        elif description:
            lines.append(f"{i}. {t['name']}: {t['description']} (palabras: {words})")
        else:
            lines.append(f"{i}. {t['name']} (palabras: {words})")
    return "\n".join(lines)


def parse_assignment(data: Any, n_texts: int, n_topics: int) -> dict[int, int]:
    """Una respuesta ``{"n° de mensaje": n° de tópico}`` como
    {posición del mensaje -> columna de la matriz}. El tópico 0 es "Otros",
    que va en la última columna. Lo que no se entiende o está fuera de rango
    no aparece en el resultado.
    """
    assigned: dict[int, int] = {}
    for message_number, topic_number in _numbers(data).items():
        if 1 <= message_number <= n_texts and 0 <= topic_number <= n_topics:
            assigned[message_number - 1] = topic_number - 1 if topic_number > 0 else n_topics
    return assigned


def _numbers(data: Any) -> dict[int, int]:
    """{n° de mensaje: n° de tópico} de una respuesta de asignación, sin lo que
    no sea un número."""
    if not isinstance(data, dict):
        return {}
    # Algunos modelos lo envuelven: {"asignaciones": {"1": 3, ...}}.
    if len(data) == 1:
        (only_value,) = data.values()
        if isinstance(only_value, dict):
            data = only_value

    numbers: dict[int, int] = {}
    for key, value in data.items():
        try:
            numbers[int(key)] = int(value)
        except (TypeError, ValueError):
            continue
    return numbers


def copied_example(data: Any, examples: list[tuple[str, str]]) -> bool:
    """Si la respuesta es la de un ejemplo con el resto de los mensajes en
    "Otros": un modelo chico a veces copia el ejemplo y rellena hasta completar
    el lote. Puede ser una respuesta legítima, por eso `_ask_json` no la
    descarta: vuelve a pedir sin ejemplos. La copia exacta la detecta él."""
    answers = _numbers(data)
    for _, respuesta in examples:
        example = _numbers(json.loads(respuesta))
        if (
            example
            and len(answers) > len(example)
            and all(answers.get(message) == topic for message, topic in example.items())
            and all(topic == 0 for message, topic in answers.items() if message not in example)
        ):
            return True
    return False


def matrix_from_keys(modelo: LLMTopicModel, keys: list[str | None]) -> NDArray[np.floating]:
    """Matriz one-hot a partir del tópico de cada texto, dado por la clave de su
    nombre (en minúsculas); None, o una clave que ya no está, va a "Otros"."""
    columns = {t["name"].casefold(): i for i, t in enumerate(modelo.topics_)}
    other_column = len(modelo.topics_)
    p_zd = np.zeros((len(keys), other_column + 1))
    for i, key in enumerate(keys):
        p_zd[i, columns.get(key, other_column) if key is not None else other_column] = 1.0
    return p_zd


def keys_from_matrix(modelo: LLMTopicModel, p_zd: NDArray[np.floating]) -> list[str | None]:
    """La inversa de `matrix_from_keys`: la clave del tópico de cada fila, o
    None si es "Otros"."""
    keys = [t["name"].casefold() for t in modelo.topics_]
    return [keys[c] if c < len(keys) else None for c in p_zd.argmax(axis=1)]


def reuse_fit(modelo: LLMTopicModel, cache: tuple | None, textos: list[str]) -> NDArray[np.floating] | None:
    """Si `textos` son los mismos del último `fit` (el `transform` que lo sigue
    en un entrenamiento), la matriz de las asignaciones de ese fit; si no, None.
    `cache` es ``(textos, claves)``, lo que guarda la estrategia al entrenar."""
    if cache is None or cache[0] != tuple(textos):
        return None
    p_zd = matrix_from_keys(modelo, cache[1])
    modelo._log.info(
        "llm_transform_done",
        total_docs=len(textos),
        other=int(p_zd[:, -1].sum()),
        reused_from_fit=True,
        secs=modelo._log.segundos,
    )
    return p_zd


def assign(modelo: LLMTopicModel, textos: list[str], fase: str = "asignacion") -> NDArray[np.floating]:
    """Asigna cada texto a un tópico de `modelo.topics_` o a "Otros", en lotes
    de `modelo.lote_asignacion` con la consigna de `fase`.

    Los vacíos van directo a "Otros", sin gastar un pedido. Los mensajes que el
    LLM no devuelve se reintentan una vez, sólo ellos; si siguen sin respuesta
    van a "Otros" y se cuentan en el log.
    """
    instruction, examples = modelo._phase(fase)
    # La consigna elige qué ve el LLM de cada tópico según la variable que use;
    # las que no aparecen en ella no se reemplazan.
    topic_lists = {
        "topicos": numbered_topics(modelo.topics_),
        "topicos_con_palabras": numbered_topics(modelo.topics_, keywords=True),
        "topicos_solo_palabras": numbered_topics(modelo.topics_, keywords=True, description=False),
    }
    other_column = len(modelo.topics_)
    p_zd = np.zeros((len(textos), other_column + 1))

    pending = []
    for i, text in enumerate(textos):
        if text and text.strip():
            pending.append(i)
        else:
            p_zd[i, other_column] = 1.0

    failed = 0
    batches = modelo._batches(pending, modelo.lote_asignacion)
    for batch_number, batch in enumerate(batches, start=1):
        missing = batch
        for _attempt in range(2):
            subset = [textos[i] for i in missing]
            data = modelo._ask_json(
                prompts_llm.renderizar(
                    instruction, **topic_lists, otros=OTHER_TOPIC_NAME,
                    mensajes=modelo._format_messages(subset),
                ),
                examples,
                max_new_tokens=ASSIGN_TOKENS_BASE + ASSIGN_TOKENS_PER_MESSAGE * len(subset),
                is_copy=lambda data: copied_example(data, examples),
            )
            assigned = parse_assignment(data, len(subset), other_column)
            for position, column in assigned.items():
                p_zd[missing[position], column] = 1.0
            missing = [doc for pos, doc in enumerate(missing) if pos not in assigned]
            if not missing:
                break
        for doc in missing:
            p_zd[doc, other_column] = 1.0
        failed += len(missing)

        modelo._log.info(
            "llm_assign_progress",
            batch=batch_number,
            total_batches=len(batches),
            failed=failed,
            secs=modelo._log.segundos,
        )

    if failed:
        modelo._log.warning(
            "llm_assign_failed_docs",
            detail=f"Sin respuesta válida del LLM: van a '{OTHER_TOPIC_NAME}'.",
            failed=failed,
            total_docs=len(textos),
        )
    modelo._log.info(
        "llm_transform_done",
        total_docs=len(textos),
        other=int(p_zd[:, other_column].sum()),
        failed=failed,
        secs=modelo._log.segundos,
    )
    return p_zd
