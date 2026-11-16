"""
Latent Dirichlet Allocation (LDA)
=================================
Propósito:
----------
Implementa el modelo generativo Latent Dirichlet Allocation (Blei, Ng & Jordan, 2003)
utilizando `scikit-learn` (`CountVectorizer` + `LatentDirichletAllocation`) sobre
la interfaz unificada `BaseTopicModel`.

¿Por qué por hilo por defecto?
------------------------------
LDA modela cada documento como una mezcla de tópicos y cada tópico como una
distribución sobre el vocabulario, apoyándose en la co-ocurrencia de palabras
dentro de cada documento. En redes sociales y foros los mensajes individuales son
muy breves y sufren de dispersión (*sparsity*); al agrupar y concatenar todos los
mensajes de un mismo hilo (`unidad = "hilo"`) como un único documento, se recupera
contexto y co-ocurrencia léxica suficiente para estimar las distribuciones
documento-tópico P(z|d) y tópico-palabra P(w|z).

Documentos fuera de vocabulario (OOV):
--------------------------------------
Si un documento no contiene ningún término del vocabulario tras la vectorización
(`doc_lengths == 0`), `LatentDirichletAllocation.transform` devolvería la
distribución prior uniforme y `argmax` lo asignaría artificialmente al tópico `0`.
Para evitar esa contaminación, `LDAModel.transform` asigna esos documentos al
tópico `-1` (`"Sin tópico"`, `is_outlier=True`) con `score = 0.0`.

Referencias:
------------
- Blei, D. M., Ng, A. Y., & Jordan, M. I. (2003). Latent Dirichlet Allocation.
  Journal of Machine Learning Research, 3, 993-1022.
- Hoffman, M., Bach, F. R., & Blei, D. M. (2010). Online Learning for Latent
  Dirichlet Allocation. NIPS 2010.
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import TYPE_CHECKING, Any, Sequence

import numpy as np

from ..resultado import Asignaciones
from ._stopwords import leer_stopwords
from .base import BaseTopicModel, _SinLog, sin_log

if TYPE_CHECKING:
    from lib.joblog import JobLog

_METODOS_APRENDIZAJE = ("batch", "online")


def _validar_entero(nombre: str, valor: Any, minimo: int | None = None) -> int:
    """Valida que `valor` sea un entero (rechazando `bool` y `float`)."""
    if isinstance(valor, bool) or not isinstance(valor, (int, np.integer)):
        raise ValueError(f"{nombre} debe ser un entero, recibió {valor!r}.")
    entero = int(valor)
    if minimo is not None and entero < minimo:
        raise ValueError(f"{nombre} debe ser >= {minimo}, recibió {entero}.")
    return entero


def _validar_real(nombre: str, valor: Any) -> float:
    """Valida que `valor` sea un número real finito (rechazando `bool`, `NaN` e `inf`)."""
    if isinstance(valor, bool) or not isinstance(valor, (int, float, np.number)):
        raise ValueError(f"{nombre} debe ser numérico, recibió {valor!r}.")
    real = float(valor)
    if not math.isfinite(real):
        raise ValueError(f"{nombre} debe ser un número finito, recibió {valor!r}.")
    return real


class LDAModel(BaseTopicModel):
    """Implementación de Latent Dirichlet Allocation adaptada a `BaseTopicModel`."""

    REQUIERE_EMBEDDINGS = False
    EXTENSION_ARTEFACTO = ".pkl"

    def __init__(
        self,
        num_topics: int = 20,
        alpha: float | None = None,
        beta: float | None = None,
        max_iter: int = 20,
        learning_method: str = "batch",
        learning_decay: float = 0.7,
        learning_offset: float = 10.0,
        batch_size: int = 128,
        min_df: int = 2,
        max_df: float = 0.95,
        max_features: int | None = None,
        top_n_words: int = 10,
        stopwords_archivo: str | None = None,
        seed: int | None = 42,
        log: JobLog | None = None,
    ) -> None:
        """Inicializa y valida los hiperparámetros del modelo LDA.

        Args:
            num_topics: Cantidad de tópicos a descubrir (K). Debe ser >= 1.
            alpha: Prior de Dirichlet documento-tópico (`doc_topic_prior`). Si es
                `None`, `scikit-learn` usa `1 / num_topics`.
            beta: Prior de Dirichlet tópico-palabra (`topic_word_prior`). Si es
                `None`, `scikit-learn` usa `1 / num_topics`.
            max_iter: Máximo de iteraciones (pasadas de EM) sobre el corpus. >= 1.
            learning_method: `"batch"` (usa todos los datos en cada iteración EM)
                u `"online"` (mini-batches con actualización variacional online).
            learning_decay: Tasa de decaimiento (kappa) en modo `"online"`. Debe
                estar en `(0.5, 1.0]`.
            learning_offset: Parámetro tau_0 (> 0) que atenúa las primeras
                iteraciones en modo `"online"`.
            batch_size: Cantidad de documentos por mini-batch en modo `"online"`.
            min_df: Mínimo de documentos en que debe aparecer un término para
                entrar al vocabulario del `CountVectorizer` (>= 1).
            max_df: Proporción máxima de documentos `(0.0, 1.0]` en que puede
                aparecer un término antes de descartarse por demasiado frecuente.
            max_features: Tamaño máximo del vocabulario (términos más frecuentes).
                `None` no impone límite.
            top_n_words: Cantidad de palabras clave por tópico por defecto en
                `get_topics()`.
            stopwords_archivo: Archivo en `lib/preprocessing/hardware` con
                stopwords adicionales para el vectorizador. `None` no aplica
                filtro adicional (el pipeline de bolsa de palabras ya las quita).
            seed: Semilla aleatoria para reproducibilidad (`None` no fija semilla).
            log: Instancia de `JobLog` del orquestador o ejecutor del cluster.

        Raises:
            ValueError: Si algún hiperparámetro está fuera de su dominio válido.
            FileNotFoundError: Si `stopwords_archivo` no existe en `hardware/`.
        """
        num_topics_val = _validar_entero("num_topics", num_topics, minimo=1)

        alpha_val: float | None = None
        if alpha is not None:
            alpha_val = _validar_real("alpha", alpha)
            if alpha_val <= 0:
                raise ValueError(f"alpha debe ser > 0 o null, recibió {alpha}.")

        beta_val: float | None = None
        if beta is not None:
            beta_val = _validar_real("beta", beta)
            if beta_val <= 0:
                raise ValueError(f"beta debe ser > 0 o null, recibió {beta}.")

        max_iter_val = _validar_entero("max_iter", max_iter, minimo=1)

        if not isinstance(learning_method, str) or learning_method not in _METODOS_APRENDIZAJE:
            raise ValueError(
                f"learning_method debe ser uno de {_METODOS_APRENDIZAJE}, "
                f"recibió {learning_method!r}."
            )

        learning_decay_val = _validar_real("learning_decay", learning_decay)
        if not (0.5 < learning_decay_val <= 1.0):
            raise ValueError(
                f"learning_decay debe estar en (0.5, 1.0], recibió {learning_decay}."
            )

        learning_offset_val = _validar_real("learning_offset", learning_offset)
        if learning_offset_val <= 0:
            raise ValueError(
                f"learning_offset debe ser > 0, recibió {learning_offset}."
            )

        batch_size_val = _validar_entero("batch_size", batch_size, minimo=1)
        min_df_val = _validar_entero("min_df", min_df, minimo=1)

        max_df_val = _validar_real("max_df", max_df)
        if not (0.0 < max_df_val <= 1.0):
            raise ValueError(f"max_df debe estar en (0.0, 1.0], recibió {max_df}.")

        max_features_val: int | None = None
        if max_features is not None:
            max_features_val = _validar_entero("max_features", max_features, minimo=1)

        top_n_words_val = _validar_entero("top_n_words", top_n_words, minimo=1)

        stopwords_val: str | None = None
        if stopwords_archivo is not None:
            if not isinstance(stopwords_archivo, str) or not stopwords_archivo.strip():
                raise ValueError(
                    "stopwords_archivo debe ser un nombre de archivo no vacío o null, "
                    f"recibió {stopwords_archivo!r}."
                )
            stopwords_val = stopwords_archivo.strip()

        seed_val: int | None = None
        if seed is not None:
            seed_val = _validar_entero("seed", seed, minimo=0)

        self._stopwords = leer_stopwords(stopwords_val) if stopwords_val else None

        self.num_topics = num_topics_val
        self.alpha = alpha_val
        self.beta = beta_val
        self.max_iter = max_iter_val
        self.learning_method = learning_method
        self.learning_decay = learning_decay_val
        self.learning_offset = learning_offset_val
        self.batch_size = batch_size_val
        self.min_df = min_df_val
        self.max_df = max_df_val
        self.max_features = max_features_val
        self.top_n_words = top_n_words_val
        self.stopwords_archivo = stopwords_val
        self.seed = seed_val
        self._log: JobLog | _SinLog = log or sin_log

        self.model = None
        self.vectorizer_ = None
        self.vocabulary_: list[str] | None = None
        self._tiene_outliers: bool = False

        self._log.info("lda_init", **self.hiperparametros())

    def hiperparametros(self) -> dict[str, Any]:
        """Diccionario serializable con los hiperparámetros de la instancia."""
        return {
            "num_topics": self.num_topics,
            "alpha": self.alpha,
            "beta": self.beta,
            "max_iter": self.max_iter,
            "learning_method": self.learning_method,
            "learning_decay": self.learning_decay,
            "learning_offset": self.learning_offset,
            "batch_size": self.batch_size,
            "min_df": self.min_df,
            "max_df": self.max_df,
            "max_features": self.max_features,
            "top_n_words": self.top_n_words,
            "stopwords_archivo": self.stopwords_archivo,
            "seed": self.seed,
        }

    # ------------------------------------------------------------------
    # Validación compartida
    # ------------------------------------------------------------------

    @staticmethod
    def _validate_ids(
        ids: Sequence[int] | None,
        texts_list: list[str],
    ) -> None:
        if ids is not None and len(ids) != len(texts_list):
            raise ValueError(
                f"La longitud de 'ids' ({len(ids)}) debe coincidir "
                f"con la de 'texts' ({len(texts_list)})."
            )

    def _ensure_fitted(self) -> None:
        if self.model is None or self.vectorizer_ is None or self.vocabulary_ is None:
            raise RuntimeError(
                "El modelo no ha sido entrenado. Llame a fit() primero."
            )

    def _crear_vectorizador(self):
        from sklearn.feature_extraction.text import CountVectorizer

        stopwords_tokenizadas: list[str] | None = None
        if self._stopwords:
            analizador = CountVectorizer().build_analyzer()
            stopwords_tokenizadas = sorted({
                token for palabra in self._stopwords for token in analizador(palabra)
            })

        return CountVectorizer(
            stop_words=stopwords_tokenizadas,
            min_df=self.min_df,
            max_df=self.max_df,
            max_features=self.max_features,
        )

    def _crear_lda(self):
        from sklearn.decomposition import LatentDirichletAllocation

        return LatentDirichletAllocation(
            n_components=self.num_topics,
            doc_topic_prior=self.alpha,
            topic_word_prior=self.beta,
            max_iter=self.max_iter,
            learning_method=self.learning_method,
            learning_decay=self.learning_decay,
            learning_offset=self.learning_offset,
            batch_size=self.batch_size,
            random_state=self.seed,
        )

    # ------------------------------------------------------------------
    # Interfaz BaseTopicModel
    # ------------------------------------------------------------------

    def fit(
        self,
        texts: Sequence[str],
        ids: Sequence[int] | None = None,
        **kwargs: Any,
    ) -> LDAModel:
        """Entrena el modelo LDA sobre los documentos provistos.

        Args:
            texts: Secuencia de textos limpios (un string por documento; cuando
                `unidad = "hilo"`, cada elemento es la concatenación de los
                mensajes del hilo).
            ids: Identificadores únicos de los documentos (`id_t` o `id_m`).
            **kwargs: No utilizado por LDAModel; si se reciben claves extra se
                emite un warning y se ignoran.

        Returns:
            self: La instancia entrenada.
        """
        if kwargs:
            self._log.warning(
                "lda_fit_kwargs_ignored",
                keys=list(kwargs.keys()),
            )

        texts_list = list(texts)
        if not texts_list:
            raise ValueError(
                "El corpus está vacío. fit() requiere al menos un documento."
            )

        self._validate_ids(ids, texts_list)

        if len(texts_list) < self.min_df:
            raise ValueError(
                f"El corpus tiene {len(texts_list)} documentos, menos que "
                f"min_df={self.min_df}. No es posible construir el vocabulario."
            )

        empty_count = sum(1 for t in texts_list if not t or not t.strip())
        if empty_count > 0:
            self._log.warning(
                "lda_empty_docs",
                empty_docs=empty_count,
                total_docs=len(texts_list),
            )

        self._log.info("lda_extracting_vocab", total_docs=len(texts_list))
        vectorizer = self._crear_vectorizador()
        try:
            X = vectorizer.fit_transform(texts_list)
        except ValueError as e:
            raise ValueError(
                f"No se pudo construir el vocabulario de LDA con min_df={self.min_df} "
                f"y max_df={self.max_df}: {e}"
            ) from e

        vocab = list(vectorizer.get_feature_names_out())
        if not vocab:
            raise ValueError(
                "El vocabulario resultante está vacío. Revise min_df, max_df o "
                "el preprocesamiento de los textos."
            )

        doc_lengths = np.asarray(X.sum(axis=1)).ravel()
        oov_mask = doc_lengths == 0
        oov_count = int(np.sum(oov_mask))
        if oov_count == len(texts_list):
            raise ValueError(
                "Ningún documento contiene términos del vocabulario luego de vectorizar."
            )
        if oov_count > 0:
            self._log.warning(
                "lda_oov_docs",
                oov_docs=oov_count,
                total_docs=len(texts_list),
            )

        self._log.info("lda_vocab_ready", vocab_size=len(vocab))
        self._log.info(
            "lda_fit_start",
            K=self.num_topics,
            alpha=self.alpha,
            beta=self.beta,
            max_iter=self.max_iter,
            learning_method=self.learning_method,
        )

        X_train = X[~oov_mask] if oov_count > 0 else X
        lda = self._crear_lda()
        lda.fit(X_train)

        self.vectorizer_ = vectorizer
        self.vocabulary_ = vocab
        self.model = lda
        self._tiene_outliers = oov_count > 0

        self._log.info(
            "lda_fit_done",
            n_iter=int(getattr(lda, "n_iter_", self.max_iter)),
            secs=self._log.segundos,
        )
        return self

    def transform(
        self,
        texts: Sequence[str],
        ids: Sequence[int] | None = None,
        **kwargs: Any,
    ) -> Asignaciones:
        """Asigna a cada documento su tópico más probable P(z|d) o `-1` si es OOV.

        Los documentos sin ningún término en el vocabulario (`doc_lengths == 0`)
        reciben `topic_idx = -1` y `score = 0.0` (tópico outlier `"Sin tópico"`),
        evitando que la distribución prior uniforme de LDA los asigne al tópico 0.

        Args:
            texts: Secuencia de textos limpios a clasificar.
            ids: Identificadores únicos de los documentos. Si es `None`, se usa
                `0..len(texts)-1`.
            **kwargs: No utilizado por LDAModel.

        Returns:
            `Asignaciones` con `ids`, `topic_idx` y `scores` (probabilidad P(z|d)
            del tópico asignado, o `0.0` para documentos OOV).
        """
        if kwargs:
            self._log.warning(
                "lda_transform_kwargs_ignored",
                keys=list(kwargs.keys()),
            )

        self._ensure_fitted()

        texts_list = list(texts)
        if not texts_list:
            raise ValueError("La secuencia de textos está vacía.")

        self._validate_ids(ids, texts_list)
        ids_arr = (
            np.arange(len(texts_list), dtype=np.int64)
            if ids is None
            else np.asarray(ids, dtype=np.int64)
        )

        X = self.vectorizer_.transform(texts_list)
        doc_lengths = np.asarray(X.sum(axis=1)).ravel()
        oov_mask = doc_lengths == 0
        oov_indices = np.flatnonzero(oov_mask)

        topic_idx = np.full(len(texts_list), -1, dtype=np.int64)
        scores = np.zeros(len(texts_list), dtype=np.float64)

        if len(oov_indices) > 0:
            self._tiene_outliers = True
            self._log.warning(
                "lda_oov_docs",
                oov_docs=int(len(oov_indices)),
                total_docs=len(texts_list),
                first_indices=oov_indices[:10].tolist(),
            )

        valid_mask = ~oov_mask
        if np.any(valid_mask):
            p_zd_valid = np.asarray(
                self.model.transform(X[valid_mask]),
                dtype=np.float64,
            )
            best_topics = p_zd_valid.argmax(axis=1)
            topic_idx[valid_mask] = best_topics
            scores[valid_mask] = p_zd_valid[
                np.arange(p_zd_valid.shape[0]),
                best_topics,
            ]

        self._log.info(
            "lda_transform_done",
            total_docs=len(texts_list),
            oov_docs=int(len(oov_indices)),
            secs=self._log.segundos,
        )
        return Asignaciones(ids=ids_arr, topic_idx=topic_idx, scores=scores)

    def get_topics(self, top_n: int | None = None) -> list[dict[str, Any]]:
        """Retorna las palabras más representativas y sus pesos P(w|z) por tópico.

        Si durante `fit()` o `transform()` hubo documentos fuera del vocabulario
        (asignados a `-1`), incluye también la entrada del tópico outlier
        `{"topic_id": -1, "name": "Sin tópico", "words": [], "is_outlier": True}`.

        Args:
            top_n: Cantidad de palabras principales a devolver por cada tópico.
                Si es `None`, usa `self.top_n_words`.

        Returns:
            Lista de diccionarios con `topic_id` (int) y `words`
            (lista de tuplas `(palabra, probabilidad)` ordenadas de mayor a menor).
        """
        self._ensure_fitted()

        n_palabras = self.top_n_words if top_n is None else _validar_entero("top_n", top_n, minimo=1)
        components = np.asarray(self.model.components_, dtype=np.float64)
        row_sums = components.sum(axis=1, keepdims=True)
        row_sums = np.where(row_sums > 0, row_sums, 1.0)
        topic_word_probs = components / row_sums

        topics: list[dict[str, Any]] = []
        if self._tiene_outliers:
            topics.append({
                "topic_id": -1,
                "name": "Sin tópico",
                "words": [],
                "is_outlier": True,
            })

        for topic_idx in range(topic_word_probs.shape[0]):
            word_probs = topic_word_probs[topic_idx]
            top_indices = word_probs.argsort()[::-1][:n_palabras]
            top_words = [
                (self.vocabulary_[i], float(word_probs[i]))
                for i in top_indices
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
        """Serializa el modelo entrenado y su vectorizador a disco (`.pkl`)."""
        import pickle
        import sklearn

        self._ensure_fitted()

        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)

        state = {
            "clase": "LDAModel",
            "sklearn_version": sklearn.__version__,
            "hiperparametros": self.hiperparametros(),
            "model": self.model,
            "vectorizer_": self.vectorizer_,
            "vocabulary_": self.vocabulary_,
            "tiene_outliers": self._tiene_outliers,
        }
        with open(path, "wb") as f:
            pickle.dump(state, f, protocol=pickle.HIGHEST_PROTOCOL)

        self._log.info("lda_model_saved", path=str(path))

    @classmethod
    def load(cls, path: str | Path, log: JobLog | None = None) -> LDAModel:
        """Carga un modelo LDA previamente serializado desde disco (`.pkl`).

        Instancia sin pasar por `__init__` para no releer archivos de stopwords
        del entorno de entrenamiento ni emitir un evento `lda_init` espurio.
        """
        import pickle
        import sklearn

        path = Path(path)
        with open(path, "rb") as f:
            state = pickle.load(f)  # noqa: S301

        if not isinstance(state, dict) or state.get("clase") != "LDAModel":
            raise ValueError(f"{path} no contiene un LDAModel válido.")

        hiperparametros = state.get("hiperparametros", {})
        instance = cls.__new__(cls)
        instance.num_topics = int(hiperparametros["num_topics"])
        instance.alpha = hiperparametros.get("alpha")
        instance.beta = hiperparametros.get("beta")
        instance.max_iter = int(hiperparametros["max_iter"])
        instance.learning_method = str(hiperparametros["learning_method"])
        instance.learning_decay = float(hiperparametros["learning_decay"])
        instance.learning_offset = float(hiperparametros["learning_offset"])
        instance.batch_size = int(hiperparametros["batch_size"])
        instance.min_df = int(hiperparametros["min_df"])
        instance.max_df = float(hiperparametros["max_df"])
        instance.max_features = hiperparametros.get("max_features")
        instance.top_n_words = int(hiperparametros["top_n_words"])
        instance.stopwords_archivo = hiperparametros.get("stopwords_archivo")
        instance.seed = hiperparametros.get("seed")
        instance._stopwords = None
        instance._log = log or sin_log

        instance.model = state["model"]
        instance.vectorizer_ = state["vectorizer_"]
        instance.vocabulary_ = state["vocabulary_"]
        instance._tiene_outliers = bool(state.get("tiene_outliers", False))

        version_guardada = state.get("sklearn_version")
        if version_guardada and version_guardada != sklearn.__version__:
            instance._log.warning(
                "lda_sklearn_version_mismatch",
                saved_version=version_guardada,
                current_version=sklearn.__version__,
            )

        instance._log.info("lda_model_loaded", path=str(path))
        return instance
