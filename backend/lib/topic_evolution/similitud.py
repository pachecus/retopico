"""
Qué tan parecidos son los tópicos de dos ventanas
=================================================
Cada medida devuelve una matriz `(tópicos de a, tópicos de b)` con valores de 0 a
1, alineada con `ventana.topicos` (el grupo «sin tópico» queda en cero).

- **mensajes**: cuántos mensajes comparten, mirando sólo los que están en las dos
  ventanas. Es exacta, pero sólo dice algo si las ventanas tienen mensajes en
  común: dos runs sobre el mismo período, o ventanas que se superponen. Entre
  ventanas contiguas no hay ninguno.
- **palabras**: el coseno entre las palabras clave. Sirve entre ventanas
  distintas y entre modelos distintos, y no necesita los mensajes. Descuenta lo que
  es común a todos los tópicos de la corrida: sin eso, en un BTM sin stopwords
  todos los tópicos son «que, de, la, el...» y se parecen entre sí.
- **centroide**: el coseno entre los promedios de los embeddings de sus mensajes.
  No depende de qué palabras eligió cada modelo, pero necesita los embeddings.
"""

from __future__ import annotations

import numpy as np

from .tipos import Ventana

METODOS = ("palabras", "mensajes", "centroide")


def _normalizar_filas(matriz: np.ndarray) -> np.ndarray:
    normas = np.linalg.norm(matriz, axis=1, keepdims=True)
    return matriz / np.where(normas == 0, 1.0, normas)


def por_palabras(a: Ventana, b: Ventana, centrar: bool = True) -> np.ndarray:
    """Coseno entre las palabras clave de los tópicos de `a` y de `b`.

    Con `centrar`, a cada tópico se le resta el promedio de los tópicos de su
    propia ventana (lo que queda en negativo se descarta): así pesa lo que lo
    distingue de los demás y no lo que comparte con todos. Se aplica sólo si la
    ventana tiene al menos 3 temas, con menos el promedio borraría todo.
    """
    vocabulario: dict[str, int] = {}
    for ventana in (a, b):
        for topico in ventana.topicos:
            if not topico.excluido:
                for palabra in topico.palabras:
                    vocabulario.setdefault(palabra, len(vocabulario))

    def matriz(ventana: Ventana) -> np.ndarray:
        m = np.zeros((len(ventana.topicos), len(vocabulario)))
        for i, topico in enumerate(ventana.topicos):
            if not topico.excluido:
                for palabra, peso in topico.palabras.items():
                    m[i, vocabulario[palabra]] = peso
        validos = ventana.indices_validos()
        if centrar and len(validos) >= 3:
            media = m[validos].mean(axis=0)
            m = np.clip(m - media, 0.0, None)
            m[[i for i in range(len(m)) if i not in validos]] = 0.0
        return _normalizar_filas(m)

    return matriz(a) @ matriz(b).T


def _ids(ventana: Ventana) -> set[int]:
    """Todos los mensajes de la ventana, en cualquier tópico o sin tópico."""
    return set().union(*(t.mensajes for t in ventana.topicos)) if ventana.topicos else set()


def mensajes_compartidos(a: Ventana, b: Ventana) -> int:
    """Cuántos mensajes aparecen en las dos ventanas, en cualquier tópico."""
    return len(_ids(a) & _ids(b))


def por_mensajes(a: Ventana, b: Ventana) -> np.ndarray:
    """Coseno entre los conjuntos de mensajes: `|A ∩ B| / sqrt(|A| · |B|)`.

    Está entre Jaccard (que castiga que un tópico chico quede adentro de uno
    grande) y la contención (que da 1 a cualquier tópico diminuto adentro de uno
    grande): vale 1 sólo si los dos tópicos tienen los mismos mensajes. Un mensaje
    que en `b` cayó en «sin tópico» cuenta en `|A|` pero no en la intersección.

    `|A|` y `|B|` cuentan sólo los mensajes que están **en las dos ventanas**. Entre
    dos runs del mismo período son todos y no cambia nada; entre ventanas que se
    superponen a medias, sin esto el mismo tema daría a lo sumo 0,5, porque la
    mitad de sus mensajes cae fuera de la parte compartida.
    """
    comunes_ab = _ids(a) & _ids(b)

    posicion_b: dict[int, int] = {}
    for j, topico in enumerate(b.topicos):
        if not topico.excluido:
            for mensaje in topico.mensajes:
                posicion_b[mensaje] = j

    comunes = np.zeros((len(a.topicos), len(b.topicos)))
    for i, topico in enumerate(a.topicos):
        if topico.excluido:
            continue
        for mensaje in topico.mensajes:
            j = posicion_b.get(mensaje)
            if j is not None:
                comunes[i, j] += 1

    def tamanios(ventana: Ventana) -> np.ndarray:
        return np.array([0 if t.excluido else len(t.mensajes & comunes_ab) for t in ventana.topicos], dtype=float)

    denominador = np.sqrt(np.outer(tamanios(a), tamanios(b)))
    return np.divide(comunes, denominador, out=np.zeros_like(comunes), where=denominador > 0)


def tiene_centroides(ventana: Ventana) -> bool:
    return any(t.centroide is not None for t in ventana.topicos if not t.excluido)


def por_centroides(a: Ventana, b: Ventana) -> np.ndarray:
    """Coseno entre los centroides de embeddings. Un tópico sin centroide queda
    en cero."""

    def matriz(ventana: Ventana) -> np.ndarray:
        dimension = next((t.centroide.shape[0] for t in ventana.topicos if t.centroide is not None), 1)
        m = np.zeros((len(ventana.topicos), dimension))
        for i, topico in enumerate(ventana.topicos):
            if not topico.excluido and topico.centroide is not None:
                m[i] = topico.centroide
        return _normalizar_filas(m)

    ma, mb = matriz(a), matriz(b)
    if ma.shape[1] != mb.shape[1]:
        raise ValueError("Los centroides de las dos ventanas tienen distinta dimensión.")
    return np.clip(ma @ mb.T, 0.0, 1.0)


def matriz_score(
    a: Ventana,
    b: Ventana,
    metodo: str = "palabras",
    pesos: dict[str, float] | None = None,
    min_compartidos: int = 30,
) -> tuple[np.ndarray, list[str]]:
    """La matriz de parecido entre `a` y `b` y qué medidas se usaron.

    `metodo` es una de `METODOS` o `"combinado"`. El combinado promedia (con
    `pesos`, igual para todas por defecto) las que tengan señal: `mensajes` sólo si
    las ventanas comparten al menos `min_compartidos` mensajes, `centroide` sólo si
    las dos tienen embeddings, `palabras` siempre.

    Raises:
        ValueError: Si el método no existe, o si se pide una medida sin su dato
            (mensajes sin mensajes en común, centroides sin embeddings).
    """
    if metodo != "combinado" and metodo not in METODOS:
        raise ValueError(f"metodo debe ser uno de {METODOS + ('combinado',)}, no {metodo!r}.")

    disponibles: dict[str, np.ndarray] = {}
    if metodo in ("palabras", "combinado"):
        disponibles["palabras"] = por_palabras(a, b)
    if metodo in ("mensajes", "combinado"):
        if mensajes_compartidos(a, b) >= (min_compartidos if metodo == "combinado" else 1):
            disponibles["mensajes"] = por_mensajes(a, b)
        elif metodo == "mensajes":
            raise ValueError(
                f"Las ventanas {a.etiqueta} y {b.etiqueta} no comparten mensajes: la medida "
                "por mensajes sólo sirve entre runs sobre el mismo período."
            )
    if metodo in ("centroide", "combinado"):
        if tiene_centroides(a) and tiene_centroides(b):
            disponibles["centroide"] = por_centroides(a, b)
        elif metodo == "centroide":
            raise ValueError("Falta calcular los centroides de embeddings de las ventanas.")

    pesos = pesos or {}
    total = sum(pesos.get(nombre, 1.0) for nombre in disponibles)
    score = sum(pesos.get(nombre, 1.0) * m for nombre, m in disponibles.items()) / total
    return score, list(disponibles)
