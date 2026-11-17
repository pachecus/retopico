"""Cuántos hilos comparten los tópicos de un run.

Es un cálculo con numpy sobre el resultado de una consulta, no una consulta: por
eso está acá y no en `crud`. `crud.topic_shared_threads` sigue existiendo, como
alias de esta función.
"""

from sqlalchemy import select
from sqlalchemy.orm import Session


def topic_shared_threads(session: Session, id_r: int) -> dict:
    """En cuántos hilos aparece cada tópico de un run y cuántos comparte cada
    par: dos tópicos comparten un hilo si los dos tienen al menos un mensaje
    en él.

    Devuelve `{"hilos": {id_dt: n}, "pares": [{"a", "b", "hilos"}]}` con
    todos los pares que comparten al menos uno, sin recortar. La cuenta es
    una multiplicación de matrices hilo × tópico: con cientos de tópicos y
    decenas de miles de hilos, recorrer los pares a mano tarda minutos.
    """
    # Acá adentro y no arriba: db_manager no depende de numpy y lo importan
    # procesos que no lo tienen. La única que llama a esto es la API.
    import numpy as np

    # También adentro: `crud` importa este módulo para dejar el alias, y al
    # tope los dos se esperarían entre sí.
    from .crud.topicos import _message_counts_by_thread_and_topic

    conteo_sq = _message_counts_by_thread_and_topic(id_r)
    rows = session.execute(select(conteo_sq.c.id_t, conteo_sq.c.id_dt)).all()
    topicos = sorted({r.id_dt for r in rows})
    if not topicos:
        return {"hilos": {}, "pares": []}
    columna = {id_dt: i for i, id_dt in enumerate(topicos)}

    por_hilo: dict[int, list[int]] = {}
    for r in rows:
        por_hilo.setdefault(r.id_t, []).append(columna[r.id_dt])
    hilos = np.zeros(len(topicos), dtype=np.int64)
    for cols in por_hilo.values():
        hilos[cols] += 1

    # Sólo los hilos con dos tópicos o más suman a algún par.
    compartidos = [cols for cols in por_hilo.values() if len(cols) > 1]
    juntos = np.zeros((len(topicos), len(topicos)), dtype=np.float64)
    lote = 5000
    for i in range(0, len(compartidos), lote):
        bloque = compartidos[i:i + lote]
        m = np.zeros((len(bloque), len(topicos)), dtype=np.float32)
        for fila, cols in enumerate(bloque):
            m[fila, cols] = 1.0
        juntos += m.T @ m

    a_idx, b_idx = np.nonzero(np.triu(juntos, k=1))
    return {
        "hilos": {topicos[i]: int(hilos[i]) for i in range(len(topicos))},
        "pares": [{"a": topicos[a], "b": topicos[b], "hilos": int(juntos[a, b])}
                  for a, b in zip(a_idx, b_idx)],
    }
