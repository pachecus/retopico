"""
Estrategia "agrupar y nombrar": los grupos salen de los embeddings (KMeans con
`num_topics` grupos) y el LLM sólo les pone nombre, con un pedido por grupo que
lleva los `lote_descubrimiento` mensajes más cercanos al centro. Un grupo sin
respuesta usable queda como "Grupo N". Inferir no usa el LLM: cada mensaje va al
centro más cercano con la misma distancia que KMeans (euclídea sobre los
embeddings normalizados), así que sobre los mismos textos da los grupos del
entrenamiento. Los centros se guardan en el `.pkl` tal como los da KMeans.

Necesita `embeddings` en la instancia: declara `REQUIERE_EMBEDDINGS` y
`ejecutar_modelo` los calcula y los pasa.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import numpy as np
from numpy.typing import NDArray

from lib import prompts_llm

from .base import Estrategia
from .comun import clean_topics, matrix_from_keys, reuse_fit, topics_from

if TYPE_CHECKING:
    from ..llm import LLMTopicModel


def _normalize(matrix: NDArray[np.floating]) -> NDArray[np.floating]:
    norms = np.linalg.norm(matrix, axis=1, keepdims=True)
    return matrix / np.where(norms == 0, 1.0, norms)


def _embeddings(textos: list[str], kwargs: dict[str, Any]) -> NDArray[np.floating]:
    embeddings = kwargs.get("embeddings")
    if embeddings is None:
        raise ValueError(
            "La estrategia agrupar_y_nombrar necesita embeddings: falta 'embeddings' en los "
            "parámetros de la instancia (el nombre de un modelo de HuggingFace, como en BERTopic)."
        )
    embeddings = np.asarray(embeddings, dtype=np.float64)
    if embeddings.shape[0] != len(textos):
        raise ValueError(f"Hay {embeddings.shape[0]} embeddings para {len(textos)} textos.")
    return embeddings


class AgruparYNombrar(Estrategia):
    nombre = "agrupar_y_nombrar"
    REQUIERE_EMBEDDINGS = True

    def __init__(self) -> None:
        self._ultimo_fit: tuple[tuple[str, ...], list[str | None]] | None = None

    def describir(self, modelo: LLMTopicModel) -> dict[str, Any]:
        return {"sample_size_ignorado": True}

    def fit(self, modelo: LLMTopicModel, textos: list[str], **kwargs: Any) -> None:
        from sklearn.cluster import KMeans

        embeddings = _embeddings(textos, kwargs)
        with_content = [i for i, t in enumerate(textos) if t and t.strip()]
        vectors = _normalize(embeddings[with_content])
        n_clusters = min(modelo.num_topics, len(with_content))
        kmeans = KMeans(n_clusters=n_clusters, random_state=modelo.seed, n_init=10).fit(vectors)
        # Normalizados sólo para elegir los mensajes que se le muestran al LLM;
        # para asignar se usan los de KMeans (ver `transform`).
        centers = _normalize(kmeans.cluster_centers_)
        modelo._log.info("llm_clusters_ready", clusters=n_clusters, docs=len(with_content))

        instruction, examples = modelo._phase("nombrar")
        topics: list[dict[str, Any]] = []
        used: set[str] = set()
        for cluster in range(n_clusters):
            members = [pos for pos, label in enumerate(kmeans.labels_) if label == cluster]
            closest = sorted(members, key=lambda pos: -float(vectors[pos] @ centers[cluster]))
            if modelo.lote_descubrimiento:
                closest = closest[:modelo.lote_descubrimiento]
            sample = [textos[with_content[pos]] for pos in closest]

            topic = None
            for _attempt in range(2):
                data = modelo._ask_json(prompts_llm.renderizar(
                    instruction, mensajes=modelo._format_messages(sample),
                ), examples)
                found = clean_topics(topics_from(data) or ([data] if isinstance(data, dict) else []))
                if found:
                    topic = found[0]
                    break
            if topic is None:
                modelo._log.warning("llm_cluster_unnamed", cluster=cluster + 1, docs=len(members))
                topic = {"name": f"Grupo {cluster + 1}", "description": "", "keywords": []}
            if topic["name"].casefold() in used:  # dos grupos con el mismo nombre
                topic["name"] = f"{topic['name']} ({cluster + 1})"
            used.add(topic["name"].casefold())
            topics.append(topic)
            modelo._log.info(
                "llm_cluster_named", cluster=cluster + 1, total=n_clusters,
                name=topic["name"], docs=len(members), secs=modelo._log.segundos,
            )

        modelo.topics_ = topics
        modelo.estado_ = {"centros": kmeans.cluster_centers_}
        keys: list[str | None] = [None] * len(textos)
        for pos, label in enumerate(kmeans.labels_):
            keys[with_content[pos]] = topics[label]["name"].casefold()
        self._ultimo_fit = (tuple(textos), keys)

    def transform(self, modelo: LLMTopicModel, textos: list[str], **kwargs: Any) -> NDArray[np.floating]:
        reused = reuse_fit(modelo, self._ultimo_fit, textos)
        if reused is not None:
            return reused
        # La regla de KMeans: el centro a menor distancia euclídea. Con los vectores
        # normalizados, |x - c|² = |x|² - 2 x·c + |c|², y |x|² es igual para todos los
        # centros. No es el coseno con el centro normalizado: en la frontera entre dos
        # grupos daría otro que el del entrenamiento.
        embeddings = _normalize(_embeddings(textos, kwargs))
        centros = np.asarray(modelo.estado_["centros"], dtype=np.float64)
        nearest = ((centros ** 2).sum(axis=1) - 2.0 * embeddings @ centros.T).argmin(axis=1)
        names = [t["name"].casefold() for t in modelo.topics_]
        keys = [names[c] if t and t.strip() else None for c, t in zip(nearest, textos)]
        p_zd = matrix_from_keys(modelo, keys)
        modelo._log.info(
            "llm_transform_done", total_docs=len(textos), other=int(p_zd[:, -1].sum()),
            by="nearest_center", secs=modelo._log.segundos,
        )
        return p_zd
