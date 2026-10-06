"""
Biterm Topic Model (BTM) Wrapper
================================
Propósito:
----------
Implementa el modelo Biterm Topic Model (BTM) utilizando la librería `bitermplus`.

¿Por qué BTM?
-------------
Modelos tradicionales como LDA asumen que cada documento contiene suficiente
co-ocurrencia interna de palabras para inferir tópicos. En textos cortos (comentarios
de YouTube, tweets, mensajes breves de foros), la escasez de palabras por documento
genera el problema de 'sparsity'.

BTM supera esto modelando la generación de pares de palabras ('biterms') agregados
a nivel de todo el corpus, lo que produce tópicos mucho más coherentes en mensajes cortos.

Referencias:
------------
- Yan, X., Guo, J., Liu, Y., Cheng, X., & Wang, Y. (2013).
  A biterm topic model for short texts. In WWW '13.
- Librería: https://github.com/maximtrp/bitermplus
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any, Sequence

import numpy as np
from numpy.typing import NDArray

from .base import BaseTopicModel

if TYPE_CHECKING:
    from lib.joblog import JobLog


class _NullLog:
    """Stub silencioso que absorbe llamadas cuando no se inyecta un JobLog.

    Implementa la misma interfaz pública de ``JobLog`` (info/warning/error)
    para que el código interno no necesite ``if self._log:`` en cada línea.
    """

    def info(self, _event: str, **_campos: Any) -> None: ...      # noqa: E704
    def warning(self, _event: str, **_campos: Any) -> None: ...    # noqa: E704
    def error(self, _event: str, **_campos: Any) -> None: ...      # noqa: E704

    @property
    def segundos(self) -> float:
        return 0.0


_null_log = _NullLog()


class BTMModel(BaseTopicModel):
    """Implementación de Biterm Topic Model adaptada a la interfaz BaseTopicModel."""

    def __init__(
        self,
        num_topics: int = 20,
        alpha: float | None = None,
        beta: float = 0.01,
        iterations: int = 1000,
        top_words_m: int = 20,
        seed: int = 42,
        log: JobLog | None = None,
    ) -> None:
        """Inicializa los hiperparámetros del modelo BTM.

        Args:
            num_topics: Cantidad de tópicos a descubrir (K). Debe ser >= 1.
            alpha: Hiperparámetro de Dirichlet para la distribución tópico-documento.
                Si es None, se calcula automáticamente como 50/K (heurística estándar).
            beta: Hiperparámetro de Dirichlet para la distribución palabra-tópico.
            iterations: Número de iteraciones de Gibbs Sampling. Debe ser >= 1.
            top_words_m: Número de palabras top por tópico para cálculos internos
                de bitermplus (parámetro M del constructor BTM). Debe ser >= 1.
            seed: Semilla aleatoria para reproducibilidad. Por defecto es 42.
            log: Instancia de :class:`~lib.joblog.JobLog` del orquestador. Si es
                None, las llamadas de logging se absorben silenciosamente.

        Raises:
            ValueError: Si num_topics, iterations o top_words_m son menores a 1.
        """
        if num_topics < 1:
            raise ValueError(f"num_topics debe ser >= 1, recibió {num_topics}.")
        if iterations < 1:
            raise ValueError(f"iterations debe ser >= 1, recibió {iterations}.")
        if top_words_m < 1:
            raise ValueError(f"top_words_m debe ser >= 1, recibió {top_words_m}.")

        self.num_topics = num_topics
        self.alpha = alpha if alpha is not None else 50.0 / num_topics
        self.beta = beta
        self.iterations = iterations
        self.top_words_m = top_words_m
        self.seed = seed if seed is not None else 42
        self._log: JobLog | _NullLog = log or _null_log

        self.model = None
        self.vocabulary_ = None
        self.matrix_ = None

        self._log.info(
            "btm_init",
            K=self.num_topics,
            alpha=self.alpha,
            beta=self.beta,
            iterations=self.iterations,
            M=self.top_words_m,
        )

    # ------------------------------------------------------------------
    # Validación compartida
    # ------------------------------------------------------------------

    @staticmethod
    def _validate_ids(
        ids: Sequence[int] | None,
        texts_list: list[str],
    ) -> None:
        """Valida que ids coincida en longitud con texts, si fue provisto.

        Raises:
            ValueError: Si las longitudes no coinciden.
        """
        if ids is not None and len(ids) != len(texts_list):
            raise ValueError(
                f"La longitud de 'ids' ({len(ids)}) debe coincidir "
                f"con la de 'texts' ({len(texts_list)})."
            )

    def _ensure_fitted(self) -> None:
        """Verifica que el modelo haya sido entrenado.

        Raises:
            RuntimeError: Si el modelo no ha sido entrenado.
        """
        if self.model is None or self.vocabulary_ is None:
            raise RuntimeError(
                "El modelo no ha sido entrenado. Llame a fit() primero."
            )

    # ------------------------------------------------------------------
    # Interfaz BaseTopicModel
    # ------------------------------------------------------------------

    def fit(
        self,
        texts: Sequence[str],
        ids: Sequence[int] | None = None,
        **kwargs: Any,
    ) -> BTMModel:
        """Entrena el modelo BTM sobre los textos limpios provistos.

        El modelo asume que los textos ya llegan limpios y normalizados desde
        el orquestador. Textos con menos de 2 palabras generarán 0 biterms;
        se emite un warning pero no se descartan, para preservar alineamiento
        con los ``ids`` originales.

        Args:
            texts: Secuencia de textos limpios (un string por documento).
            ids: Identificadores únicos de los mensajes. Si se proveen,
                se valida que su longitud coincida con la de texts.
            **kwargs: No utilizado por BTMModel. Si se pasan argumentos
                se emite un warning indicando que serán ignorados.

        Returns:
            self: La instancia del modelo entrenada.

        Raises:
            ValueError: Si el corpus está vacío, no genera biterms,
                o ids no coincide en longitud.
        """
        import bitermplus as btm

        if kwargs:
            self._log.warning(
                "btm_fit_kwargs_ignored",
                keys=list(kwargs.keys()),
            )

        texts_list = list(texts)

        # --- Validación de entrada ---
        if not texts_list:
            raise ValueError(
                "El corpus está vacío. fit() requiere al menos un documento."
            )

        self._validate_ids(ids, texts_list)

        # Advertir sobre textos con menos de 2 palabras (generan 0 biterms)
        short_count = sum(1 for t in texts_list if len(t.split()) < 2)
        if short_count > 0:
            self._log.warning(
                "btm_short_docs",
                short_docs=short_count,
                total_docs=len(texts_list),
            )

        # 1. Extraer vocabulario y frecuencias
        self._log.info("btm_extracting_vocab", total_docs=len(texts_list))
        self.matrix_, self.vocabulary_, _ = btm.get_words_freqs(texts_list)
        self._log.info("btm_vocab_ready", vocab_size=len(self.vocabulary_))

        # 2. Vectorizar documentos
        docs_vec = btm.get_vectorized_docs(texts_list, self.vocabulary_)

        # 3. Extraer biterms
        biterms = btm.get_biterms(docs_vec)

        total_biterms = sum(len(b) for b in biterms)
        if total_biterms == 0:
            raise ValueError(
                "El corpus generó 0 biterms en total. Todos los documentos "
                "tienen menos de 2 palabras del vocabulario. No es posible "
                "entrenar BTM."
            )
        self._log.info("btm_biterms_ready", total_biterms=total_biterms)

        # 4. Inicializar y entrenar el modelo
        self._log.info(
            "btm_gibbs_start",
            K=self.num_topics,
            alpha=self.alpha,
            beta=self.beta,
            iterations=self.iterations,
        )
        self.model = btm.BTM(
            self.matrix_,
            self.vocabulary_,
            seed=self.seed,
            T=self.num_topics,
            M=self.top_words_m,
            alpha=self.alpha,
            beta=self.beta,
        )
        self.model.fit(biterms, iterations=self.iterations)
        self._log.info("btm_fit_done", secs=self._log.segundos)

        return self

    def transform(
        self,
        texts: Sequence[str],
        ids: Sequence[int] | None = None,
        **kwargs: Any,
    ) -> NDArray[np.floating]:
        """Infiere la distribución documento-tópico P(z|d) para los textos dados.

        Textos cuyas palabras estén completamente fuera del vocabulario aprendido
        recibirán una distribución determinada internamente por bitermplus
        (típicamente uniforme) y se emitirá un warning.

        Args:
            texts: Secuencia de textos limpios a clasificar.
            ids: Identificadores únicos. Se valida longitud, pero no altera
                la estructura de salida. El caller es responsable de asociar
                cada fila del resultado con su id correspondiente via
                ``zip(ids, result)``.
            **kwargs: No utilizado por BTMModel. Si se pasan argumentos
                se emite un warning indicando que serán ignorados.

        Returns:
            Matriz numpy de forma ``(n_docs, n_topics)`` con las probabilidades
            ``P(z|d)`` para cada documento y tópico.

        Raises:
            RuntimeError: Si el modelo no ha sido entrenado.
            ValueError: Si texts está vacío o ids no coincide en longitud.
        """
        import bitermplus as btm

        if kwargs:
            self._log.warning(
                "btm_transform_kwargs_ignored",
                keys=list(kwargs.keys()),
            )

        self._ensure_fitted()

        texts_list = list(texts)

        if not texts_list:
            raise ValueError("La secuencia de textos está vacía.")

        # Validar ids ANTES del cómputo de inferencia
        self._validate_ids(ids, texts_list)

        # Detectar documentos con todas las palabras fuera del vocabulario (OOV)
        vocab_set = set(self.vocabulary_)
        oov_indices = [
            i
            for i, t in enumerate(texts_list)
            if not any(word in vocab_set for word in t.split())
        ]
        if oov_indices:
            self._log.warning(
                "btm_oov_docs",
                oov_docs=len(oov_indices),
                total_docs=len(texts_list),
                first_indices=oov_indices[:10],
            )

        # Vectorizar los textos usando el vocabulario aprendido
        docs_vec = btm.get_vectorized_docs(texts_list, self.vocabulary_)

        # Inferencia — retorno consistente: siempre numpy.ndarray
        p_zd = self.model.transform(docs_vec)

        self._log.info(
            "btm_transform_done",
            total_docs=len(texts_list),
            secs=self._log.segundos,
        )

        return p_zd

    def get_topics(self, top_n: int = 10) -> list[dict[str, Any]]:
        """Retorna las palabras más representativas y sus pesos P(w|z) por tópico.

        Args:
            top_n: Cantidad de palabras principales a devolver por cada tópico.

        Returns:
            Lista de diccionarios, cada uno con:
            - ``topic_id`` (int): Índice del tópico.
            - ``words`` (list[tuple[str, float]]): Palabras y pesos P(w|z)
              ordenados de mayor a menor probabilidad.

        Raises:
            RuntimeError: Si el modelo no ha sido entrenado.
        """
        self._ensure_fitted()

        topics = []
        topic_words_matrix = self.model.matrix_topics_words_

        # Iterar sobre la dimensión real de la matriz en lugar de self.num_topics
        # para prevenir IndexError si bitermplus ajustó internamente la cantidad.
        actual_num_topics = topic_words_matrix.shape[0]
        if actual_num_topics != self.num_topics:
            self._log.warning(
                "btm_topic_count_mismatch",
                actual=actual_num_topics,
                requested=self.num_topics,
            )

        for topic_idx in range(actual_num_topics):
            # Obtener las probabilidades de las palabras para este tópico P(w|z)
            word_probs = topic_words_matrix[topic_idx]

            # Ordenar índices de mayor a menor probabilidad
            top_word_indices = word_probs.argsort()[::-1][:top_n]

            # Extraer las palabras y sus pesos
            top_words = [
                (self.vocabulary_[i], float(word_probs[i]))
                for i in top_word_indices
            ]

            topics.append({
                "topic_id": topic_idx,
                "words": top_words,
            })

        return topics

    # ------------------------------------------------------------------
    # Serialización
    # ------------------------------------------------------------------

    def save(self, path: str | Path) -> None:
        """Serializa el modelo entrenado a disco.

        Guarda todos los hiperparámetros y el estado interno necesario para
        restaurar el modelo sin necesidad de re-entrenar.

        Args:
            path: Ruta del archivo donde guardar el modelo (extensión .pkl).

        Raises:
            RuntimeError: Si el modelo no ha sido entrenado.
        """
        import pickle

        self._ensure_fitted()

        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)

        state = {
            "num_topics": self.num_topics,
            "alpha": self.alpha,
            "beta": self.beta,
            "iterations": self.iterations,
            "top_words_m": self.top_words_m,
            "seed": self.seed,
            "model": self.model,
            "vocabulary_": self.vocabulary_,
            "matrix_": self.matrix_,
        }
        with open(path, "wb") as f:
            pickle.dump(state, f, protocol=pickle.HIGHEST_PROTOCOL)

        self._log.info("btm_model_saved", path=str(path))

    @classmethod
    def load(cls, path: str | Path, log: JobLog | None = None) -> BTMModel:
        """Carga un modelo previamente serializado desde disco.

        Args:
            path: Ruta del archivo del modelo (.pkl).
            log: Instancia de :class:`~lib.joblog.JobLog` del orquestador.

        Returns:
            Instancia de BTMModel con el estado interno restaurado, lista
            para llamar a ``transform()`` y ``get_topics()`` sin re-entrenar.

        Raises:
            FileNotFoundError: Si el archivo no existe.
        """
        import pickle

        path = Path(path)
        with open(path, "rb") as f:
            state = pickle.load(f)  # noqa: S301

        instance = cls(
            num_topics=state["num_topics"],
            alpha=state["alpha"],
            beta=state["beta"],
            iterations=state["iterations"],
            top_words_m=state["top_words_m"],
            seed=state["seed"],
            log=log,
        )
        instance.model = state["model"]
        instance.vocabulary_ = state["vocabulary_"]
        instance.matrix_ = state["matrix_"]

        instance._log.info("btm_model_loaded", path=str(path))
        return instance
