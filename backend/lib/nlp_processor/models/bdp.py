"""
Biterm Dirichlet Process (BDP) Topic Model
==========================================
Propósito:
----------
Implementa el modelo no paramétrico Biterm Dirichlet Process (BDP) para textos
cortos bajo la interfaz común `BaseTopicModel`.

¿Por qué BDP?
-------------
Al igual que BTM (Biterm Topic Model), BDP resuelve el problema de escasez de
co-ocurrencias ('sparsity') en textos breves (tweets, comentarios de YouTube,
mensajes de foros) modelando directamente pares de palabras ('biterms') a nivel
de todo el corpus.

A diferencia de BTM —que exige fijar de antemano la cantidad de tópicos K
mediante un prior Dirichlet simétrico—, BDP utiliza un Proceso de Dirichlet
(esquema Chinese Restaurant Process en un muestreador de Gibbs colapsado) que
permite crear y extinguir tópicos dinámicamente durante el entrenamiento según
el parámetro de concentración `alpha`.

Referencias:
------------
- Yan, X., Guo, J., Liu, Y., Cheng, X., & Wang, Y. (2013).
  A biterm topic model for short texts. In WWW '13.
- Neal, R. M. (2000). Markov chain sampling methods for Dirichlet process
  mixture models. Journal of Computational and Graphical Statistics, 9(2).
- Yin, J., & Wang, J. (2014 / 2016). Dirichlet Process Biterm-based Mixture
  Models for short text clustering.
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any, Sequence

import numpy as np
from numpy.typing import NDArray

from .base import BaseTopicModel

if TYPE_CHECKING:
    from lib.joblog import JobLog

try:
    from numba import njit as _njit

    _HAS_NUMBA = True
except ImportError:  # pragma: no cover - fallback cuando numba no está instalado
    _HAS_NUMBA = False

    def _njit(*_args: Any, **_kwargs: Any) -> Any:
        def _decorator(func: Any) -> Any:
            return func

        return _decorator


class _NullLog:
    """Stub silencioso que absorbe llamadas cuando no se inyecta un JobLog.

    Implementa la misma interfaz pública de ``JobLog`` (info/warning/error)
    para que el código interno no necesite ``if self._log:`` en cada línea.
    """

    def info(self, _event: str, **_campos: Any) -> None: ...      # noqa: E704
    def warning(self, _event: str, **_campos: Any) -> None: ...   # noqa: E704
    def error(self, _event: str, **_campos: Any) -> None: ...     # noqa: E704

    @property
    def segundos(self) -> float:
        return 0.0


_null_log = _NullLog()


# ---------------------------------------------------------------------------
# Núcleo compilado de Collapsed Gibbs Sampling con Chinese Restaurant Process
# ---------------------------------------------------------------------------


@_njit(cache=True)
def _crp_gibbs_loop(
    w1_arr: NDArray[np.int32],
    w2_arr: NDArray[np.int32],
    z: NDArray[np.int32],
    n_z: NDArray[np.int32],
    n_wz: NDArray[np.int32],
    active_slots: NDArray[np.int32],
    slot_pos: NDArray[np.int32],
    free_slots: NDArray[np.int32],
    n_active: int,
    n_free: int,
    vocab_size: int,
    alpha: float,
    beta: float,
    max_topics: int,
    iterations: int,
    seed: int,
) -> tuple[int, int]:
    """Ejecuta el muestreo de Gibbs colapsado del Proceso de Dirichlet sobre biterms.

    Mantiene los tópicos activos compactados mediante `active_slots` y una pila
    `free_slots` para que tanto la creación de un nuevo tópico como la eliminación
    de un tópico vacío ocurran en tiempo O(1) sin reetiquetar el vector `z`.
    """
    np.random.seed(seed)
    num_biterms = w1_arr.shape[0]
    v_beta = float(vocab_size) * beta
    # Peso de abrir un tópico nuevo: alpha * beta * (beta + igual) / ((V * beta) * (V * beta + 1)),
    # con `igual` = 1 si las dos palabras del biterm son la misma (ver el paso 2).
    new_topic_base = (alpha * beta) / (v_beta * (v_beta + 1.0))

    cum_weights = np.empty(max_topics + 1, dtype=np.float64)

    for _it in range(iterations):
        for i in range(num_biterms):
            w1 = w1_arr[i]
            w2 = w2_arr[i]
            old_slot = z[i]

            # 1. Descontar el biterm actual de su tópico
            n_z[old_slot] -= 1
            n_wz[old_slot, w1] -= 1
            n_wz[old_slot, w2] -= 1

            # Si el tópico quedó sin biterms, liberarlo en O(1)
            if n_z[old_slot] == 0:
                pos = slot_pos[old_slot]
                last_slot = active_slots[n_active - 1]
                active_slots[pos] = last_slot
                slot_pos[last_slot] = pos
                slot_pos[old_slot] = -1
                n_active -= 1

                free_slots[n_free] = old_slot
                n_free += 1

            # 2. Calcular pesos no normalizados para los tópicos activos. Las dos
            # palabras se sacan una tras otra del mismo tópico: si son la misma, la
            # segunda ya cuenta la primera, y su conteo lleva un +1.
            igual = 1.0 if w1 == w2 else 0.0
            total_weight = 0.0
            for idx in range(n_active):
                s = active_slots[idx]
                nz_s = float(n_z[s])
                denom = (2.0 * nz_s + v_beta) * (2.0 * nz_s + v_beta + 1.0)
                numer = nz_s * (float(n_wz[s, w1]) + beta) * (float(n_wz[s, w2]) + beta + igual)
                total_weight += numer / denom
                cum_weights[idx] = total_weight

            # Posibilidad de abrir un nuevo tópico si no se alcanzó el tope
            can_open_new = n_active < max_topics and n_free > 0
            if can_open_new:
                total_weight += new_topic_base * (beta + igual)
                cum_weights[n_active] = total_weight

            # 3. Muestrear tópico proporcionalmente a los pesos acumulados
            u = np.random.random() * total_weight

            # Búsqueda binaria sobre cum_weights
            hi = n_active if can_open_new else (n_active - 1)
            lo = 0
            while lo < hi:
                mid = (lo + hi) >> 1
                if u <= cum_weights[mid]:
                    hi = mid
                else:
                    lo = mid + 1
            chosen_idx = lo

            if chosen_idx < n_active:
                new_slot = active_slots[chosen_idx]
            else:
                # Abrir un tópico nuevo tomando un slot libre de la pila
                n_free -= 1
                new_slot = free_slots[n_free]
                active_slots[n_active] = new_slot
                slot_pos[new_slot] = n_active
                n_active += 1

            # 4. Asignar el biterm al tópico elegido y actualizar conteos
            z[i] = new_slot
            n_z[new_slot] += 1
            n_wz[new_slot, w1] += 1
            n_wz[new_slot, w2] += 1

    return n_active, n_free


def _extract_doc_biterms(
    doc: Sequence[int] | NDArray[np.integer], win: int = 15
) -> tuple[NDArray[np.int32], NDArray[np.int32]]:
    """Genera los pares de palabras (biterms) de un documento dentro de una ventana.

    Devuelve dos arrays 1D (w1_arr, w2_arr) de tipo int32. Si el documento tiene
    menos de 2 palabras, devuelve arrays vacíos.
    """
    arr = np.asarray(doc, dtype=np.int32)
    doc_len = arr.shape[0]
    if doc_len < 2:
        return np.empty(0, dtype=np.int32), np.empty(0, dtype=np.int32)

    starts_idx = np.arange(doc_len - 1)
    counts = np.minimum(win - 1, doc_len - 1 - starts_idx)
    total = int(counts.sum())
    if total == 0:
        return np.empty(0, dtype=np.int32), np.empty(0, dtype=np.int32)

    i_idx = np.repeat(starts_idx, counts)
    group_starts = np.concatenate(([0], np.cumsum(counts)[:-1]))
    offsets = np.arange(total) - np.repeat(group_starts, counts) + 1
    j_idx = i_idx + offsets

    w1 = arr[i_idx]
    w2 = arr[j_idx]
    return np.minimum(w1, w2), np.maximum(w1, w2)


def _flatten_biterms(
    biterms_per_doc: Sequence[Sequence[Sequence[int]]],
) -> tuple[NDArray[np.int32], NDArray[np.int32]]:
    """Convierte la lista anidada de biterms por documento en dos vectores 1D."""
    total = sum(len(doc_b) for doc_b in biterms_per_doc)
    w1_arr = np.empty(total, dtype=np.int32)
    w2_arr = np.empty(total, dtype=np.int32)

    cursor = 0
    for doc_b in biterms_per_doc:
        n_b = len(doc_b)
        if n_b == 0:
            continue
        arr = np.asarray(doc_b, dtype=np.int32)
        w1_arr[cursor : cursor + n_b] = arr[:, 0]
        w2_arr[cursor : cursor + n_b] = arr[:, 1]
        cursor += n_b

    return w1_arr, w2_arr


class BDPModel(BaseTopicModel):
    """Implementación de Biterm Dirichlet Process adaptada a BaseTopicModel."""

    def __init__(
        self,
        alpha: float = 1.0,
        beta: float = 0.01,
        initial_topics: int = 1,
        max_topics: int = 100,
        min_biterms: int = 5,
        iterations: int = 1000,
        top_words_m: int = 20,
        seed: int = 42,
        log: JobLog | None = None,
    ) -> None:
        """Inicializa y valida los hiperparámetros del modelo BDP.

        Args:
            alpha: Parámetro de concentración del Proceso de Dirichlet (> 0).
                Controla la propensión a abrir nuevos tópicos.
            beta: Hiperparámetro de Dirichlet para la distribución palabra-tópico (> 0).
            initial_topics: Cantidad inicial de tópicos al arrancar el muestreo (>= 1).
            max_topics: Tope máximo de tópicos activos simultáneos (>= initial_topics).
            min_biterms: Umbral de poda al finalizar el muestreo: los micro-tópicos
                con menos biterms que este valor se consolidan en los tópicos
                principales (>= 1).
            iterations: Número de iteraciones de Collapsed Gibbs Sampling (>= 1).
            top_words_m: Cantidad de palabras top por tópico por defecto (>= 1).
            seed: Semilla aleatoria para reproducibilidad. Por defecto 42.
            log: Instancia de :class:`~lib.joblog.JobLog` del orquestador.

        Raises:
            ValueError: Si algún hiperparámetro está fuera de su dominio válido.
        """
        if alpha is None or float(alpha) <= 0.0:
            raise ValueError(f"alpha debe ser > 0, recibió {alpha}.")
        if beta is None or float(beta) <= 0.0:
            raise ValueError(f"beta debe ser > 0, recibió {beta}.")
        if initial_topics < 1:
            raise ValueError(
                f"initial_topics debe ser >= 1, recibió {initial_topics}."
            )
        if max_topics < 1:
            raise ValueError(f"max_topics debe ser >= 1, recibió {max_topics}.")
        if max_topics < initial_topics:
            raise ValueError(
                f"max_topics ({max_topics}) debe ser >= initial_topics ({initial_topics})."
            )
        if min_biterms < 1:
            raise ValueError(f"min_biterms debe ser >= 1, recibió {min_biterms}.")
        if iterations < 1:
            raise ValueError(f"iterations debe ser >= 1, recibió {iterations}.")
        if top_words_m < 1:
            raise ValueError(f"top_words_m debe ser >= 1, recibió {top_words_m}.")

        self.alpha = float(alpha)
        self.beta = float(beta)
        self.initial_topics = int(initial_topics)
        self.max_topics = int(max_topics)
        self.min_biterms = int(min_biterms)
        self.iterations = int(iterations)
        self.top_words_m = int(top_words_m)
        self.seed = int(seed) if seed is not None else 42
        self._log: JobLog | _NullLog = log or _null_log

        # Estado aprendido en fit()
        self.vocabulary_: NDArray[Any] | None = None
        self.matrix_: Any = None
        self.num_topics_: int = 0
        self.theta_: NDArray[np.float64] | None = None
        self.phi_: NDArray[np.float64] | None = None
        self.topic_counts_: NDArray[np.int64] | None = None

        self._log.info(
            "bdp_init",
            alpha=self.alpha,
            beta=self.beta,
            initial_topics=self.initial_topics,
            max_topics=self.max_topics,
            min_biterms=self.min_biterms,
            iterations=self.iterations,
            M=self.top_words_m,
            numba=_HAS_NUMBA,
        )

        if not _HAS_NUMBA:
            self._log.warning(
                "bdp_numba_no_instalado",
                mensaje=(
                    "Numba no está instalado en el entorno. El modelo BDP funcionará con el "
                    "fallback en NumPy puro, pero el muestreo de Gibbs será significativamente "
                    "más lento. Verifique que 'numba' y 'llvmlite' estén instalados correctamente."
                ),
            )

    @property
    def matrix_topics_words_(self) -> NDArray[np.float64]:
        """Matriz P(w|z) de forma (K, V), análoga al atributo de bitermplus."""
        self._ensure_fitted()
        assert self.phi_ is not None
        return self.phi_

    # ------------------------------------------------------------------
    # Validación compartida
    # ------------------------------------------------------------------

    @staticmethod
    def _validate_ids(
        ids: Sequence[int] | None,
        texts_list: list[str],
    ) -> None:
        """Valida que ids coincida en longitud con texts, si fue provisto."""
        if ids is not None and len(ids) != len(texts_list):
            raise ValueError(
                f"La longitud de 'ids' ({len(ids)}) debe coincidir "
                f"con la de 'texts' ({len(texts_list)})."
            )

    def _ensure_fitted(self) -> None:
        """Verifica que el modelo haya sido entrenado."""
        if (
            self.vocabulary_ is None
            or self.phi_ is None
            or self.theta_ is None
            or self.num_topics_ < 1
        ):
            raise RuntimeError(
                "El modelo no ha sido entrenado. Llame a fit() primero."
            )

    # ------------------------------------------------------------------
    # Entrenamiento y consolidación de tópicos
    # ------------------------------------------------------------------

    def _fit_crp(
        self,
        w1_arr: NDArray[np.int32],
        w2_arr: NDArray[np.int32],
        vocab_size: int,
    ) -> None:
        """Inicializa las estructuras del CRP, ejecuta Gibbs y poda micro-tópicos."""
        num_biterms = len(w1_arr)
        k_init = min(self.initial_topics, self.max_topics, num_biterms)

        rng = np.random.default_rng(self.seed)
        z = rng.integers(0, k_init, size=num_biterms, dtype=np.int32)

        n_z = np.zeros(self.max_topics, dtype=np.int32)
        n_wz = np.zeros((self.max_topics, vocab_size), dtype=np.int32)

        for i in range(num_biterms):
            slot = z[i]
            n_z[slot] += 1
            n_wz[slot, w1_arr[i]] += 1
            n_wz[slot, w2_arr[i]] += 1

        # Registrar únicamente los slots que efectivamente recibieron al menos 1 biterm
        active_slots = np.full(self.max_topics, -1, dtype=np.int32)
        slot_pos = np.full(self.max_topics, -1, dtype=np.int32)
        free_slots = np.full(self.max_topics, -1, dtype=np.int32)

        n_active = 0
        n_free = 0
        for s in range(self.max_topics):
            if n_z[s] > 0:
                active_slots[n_active] = s
                slot_pos[s] = n_active
                n_active += 1
            else:
                free_slots[self.max_topics - 1 - n_free] = s
                n_free += 1
        # Alinear la pila free_slots en los primeros n_free elementos
        if n_free > 0:
            free_slots[:n_free] = free_slots[self.max_topics - n_free :][::-1]

        n_active, n_free = _crp_gibbs_loop(
            w1_arr=w1_arr,
            w2_arr=w2_arr,
            z=z,
            n_z=n_z,
            n_wz=n_wz,
            active_slots=active_slots,
            slot_pos=slot_pos,
            free_slots=free_slots,
            n_active=n_active,
            n_free=n_free,
            vocab_size=vocab_size,
            alpha=self.alpha,
            beta=self.beta,
            max_topics=self.max_topics,
            iterations=self.iterations,
            seed=self.seed,
        )

        raw_active = [int(active_slots[idx]) for idx in range(n_active) if n_z[active_slots[idx]] > 0]
        kept_slots = [s for s in raw_active if n_z[s] >= self.min_biterms]

        # Salvaguarda: si ningún tópico superó min_biterms, conservar el más grande
        if not kept_slots:
            best_slot = max(raw_active, key=lambda s: int(n_z[s]))
            kept_slots = [best_slot]

        # Ordenar de mayor a menor tamaño (empates por índice de slot para determinismo)
        kept_slots.sort(key=lambda s: (-int(n_z[s]), s))
        kept_set = set(kept_slots)

        pruned_topics = len(raw_active) - len(kept_slots)
        reassigned_biterms = 0

        # Si hubo micro-tópicos podados, reasignar sus biterms al tópico consolidado más afín
        if pruned_topics > 0:
            kept_arr = np.asarray(kept_slots, dtype=np.int32)
            v_beta = float(vocab_size) * self.beta
            for i in range(num_biterms):
                if int(z[i]) not in kept_set:
                    w1 = w1_arr[i]
                    w2 = w2_arr[i]
                    nz_k = n_z[kept_arr].astype(np.float64)
                    denom = (2.0 * nz_k + v_beta) * (2.0 * nz_k + v_beta + 1.0)
                    igual = 1.0 if w1 == w2 else 0.0
                    numer = (
                        nz_k
                        * (n_wz[kept_arr, w1].astype(np.float64) + self.beta)
                        * (n_wz[kept_arr, w2].astype(np.float64) + self.beta + igual)
                    )
                    best_k = int(kept_arr[int(np.argmax(numer / denom))])
                    z[i] = best_k
                    n_z[best_k] += 1
                    n_wz[best_k, w1] += 1
                    n_wz[best_k, w2] += 1
                    reassigned_biterms += 1

            # Reordenar tras la consolidación
            kept_slots.sort(key=lambda s: (-int(n_z[s]), s))
            self._log.info(
                "bdp_topics_pruned",
                raw_topics=len(raw_active),
                kept_topics=len(kept_slots),
                pruned_topics=pruned_topics,
                reassigned_biterms=reassigned_biterms,
            )

        k_final = len(kept_slots)
        counts = np.array([n_z[s] for s in kept_slots], dtype=np.int64)
        word_counts = np.array([n_wz[s] for s in kept_slots], dtype=np.float64)

        # Estimación posterior de theta = P(z) y phi = P(w|z)
        self.num_topics_ = k_final
        self.topic_counts_ = counts
        self.theta_ = (counts.astype(np.float64) + self.alpha / k_final) / (
            float(counts.sum()) + self.alpha
        )
        self.phi_ = (word_counts + self.beta) / (
            2.0 * counts[:, np.newaxis].astype(np.float64) + float(vocab_size) * self.beta
        )

    # ------------------------------------------------------------------
    # Interfaz BaseTopicModel
    # ------------------------------------------------------------------

    def fit(
        self,
        texts: Sequence[str],
        ids: Sequence[int] | None = None,
        **kwargs: Any,
    ) -> BDPModel:
        """Entrena el modelo BDP sobre los textos limpios provistos.

        Args:
            texts: Secuencia de textos limpios (un string por documento).
            ids: Identificadores únicos de los mensajes. Si se proveen,
                se valida que su longitud coincida con la de texts.
            **kwargs: No utilizado por BDPModel. Si se pasan argumentos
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
                "bdp_fit_kwargs_ignored",
                keys=list(kwargs.keys()),
            )

        texts_list = list(texts)

        if not texts_list:
            raise ValueError(
                "El corpus está vacío. fit() requiere al menos un documento."
            )

        self._validate_ids(ids, texts_list)

        short_count = sum(1 for t in texts_list if len(t.split()) < 2)
        if short_count > 0:
            self._log.warning(
                "bdp_short_docs",
                short_docs=short_count,
                total_docs=len(texts_list),
            )

        # 1. Extraer vocabulario y frecuencias con bitermplus
        self._log.info("bdp_extracting_vocab", total_docs=len(texts_list))
        self.matrix_, self.vocabulary_, _ = btm.get_words_freqs(texts_list)
        vocab_size = len(self.vocabulary_)
        self._log.info("bdp_vocab_ready", vocab_size=vocab_size)

        # 2. Vectorizar documentos y extraer biterms
        docs_vec = btm.get_vectorized_docs(texts_list, self.vocabulary_)
        biterms = btm.get_biterms(docs_vec)

        w1_arr, w2_arr = _flatten_biterms(biterms)
        total_biterms = len(w1_arr)
        if total_biterms == 0:
            raise ValueError(
                "El corpus generó 0 biterms en total. Todos los documentos "
                "tienen menos de 2 palabras del vocabulario. No es posible "
                "entrenar BDP."
            )
        self._log.info("bdp_biterms_ready", total_biterms=total_biterms)

        # 3. Ejecutar muestreo de Gibbs colapsado no paramétrico (CRP)
        if not _HAS_NUMBA:
            self._log.warning(
                "bdp_numba_no_instalado",
                mensaje=(
                    "Numba no está instalado en el entorno. El muestreo de Gibbs de BDP se "
                    "ejecutará en NumPy puro (considerablemente más lento). Verifique la "
                    "instalación de 'numba' y 'llvmlite'."
                ),
            )
        self._log.info(
            "bdp_gibbs_start",
            alpha=self.alpha,
            beta=self.beta,
            initial_topics=self.initial_topics,
            max_topics=self.max_topics,
            min_biterms=self.min_biterms,
            iterations=self.iterations,
        )
        self._fit_crp(w1_arr, w2_arr, vocab_size)
        self._log.info(
            "bdp_fit_done",
            discovered_topics=self.num_topics_,
            secs=self._log.segundos,
        )

        return self

    def transform(
        self,
        texts: Sequence[str],
        ids: Sequence[int] | None = None,
        **kwargs: Any,
    ) -> NDArray[np.floating]:
        """Infiere la distribución documento-tópico P(z|d) para los textos dados.

        Utiliza la formulación 'sum_b' de BTM sobre los K tópicos descubiertos
        por el Proceso de Dirichlet:
            P(z|d) = sum_b P(z|b) P(b|d)

        Args:
            texts: Secuencia de textos limpios a clasificar.
            ids: Identificadores únicos. Se valida longitud, pero no altera
                la estructura de salida.
            **kwargs: No utilizado por BDPModel. Si se pasan argumentos
                se emite un warning indicando que serán ignorados.

        Returns:
            Matriz numpy de forma ``(n_docs, num_topics_)`` con las
            probabilidades ``P(z|d)`` para cada documento y tópico.

        Raises:
            RuntimeError: Si el modelo no ha sido entrenado.
            ValueError: Si texts está vacío o ids no coincide en longitud.
        """
        import bitermplus as btm

        if kwargs:
            self._log.warning(
                "bdp_transform_kwargs_ignored",
                keys=list(kwargs.keys()),
            )

        self._ensure_fitted()
        assert self.vocabulary_ is not None
        assert self.theta_ is not None
        assert self.phi_ is not None

        texts_list = list(texts)
        if not texts_list:
            raise ValueError("La secuencia de textos está vacía.")

        self._validate_ids(ids, texts_list)

        vocab_set = set(self.vocabulary_)
        oov_indices = [
            i
            for i, t in enumerate(texts_list)
            if not any(word in vocab_set for word in t.split())
        ]
        if oov_indices:
            self._log.warning(
                "bdp_oov_docs",
                oov_docs=len(oov_indices),
                total_docs=len(texts_list),
                first_indices=oov_indices[:10],
            )

        docs_vec = btm.get_vectorized_docs(texts_list, self.vocabulary_)

        n_docs = len(texts_list)
        k_topics = self.num_topics_
        p_zd = np.zeros((n_docs, k_topics), dtype=np.float64)

        theta = self.theta_
        phi = self.phi_
        uniform = np.full(k_topics, 1.0 / k_topics, dtype=np.float64)

        for d_idx in range(n_docs):
            vec = docs_vec[d_idx]
            if len(vec) >= 2:
                w1, w2 = _extract_doc_biterms(vec)
                if len(w1) > 0:
                    # (K, B_d): P(z, b) = P(z) * P(w1|z) * P(w2|z)
                    p_zb = theta[:, np.newaxis] * phi[:, w1] * phi[:, w2]
                    col_sums = p_zb.sum(axis=0, keepdims=True)
                    valid_cols = col_sums > 0.0
                    if np.all(valid_cols):
                        p_zb /= col_sums
                    else:
                        p_zb = np.where(valid_cols, p_zb / np.where(valid_cols, col_sums, 1.0), 1.0 / k_topics)
                    p_zd[d_idx] = p_zb.mean(axis=1)
                else:
                    p_zd[d_idx] = theta
            elif len(vec) == 1:
                # Documento de una sola palabra en vocabulario: pseudo-biterm (w, w)
                w = int(vec[0])
                p_zw = theta * (phi[:, w] ** 2)
                s = float(p_zw.sum())
                p_zd[d_idx] = (p_zw / s) if s > 0.0 else uniform
            else:
                # Documento vacío o completamente OOV: igual que bitermplus, usa el prior theta
                p_zd[d_idx] = theta

        self._log.info(
            "bdp_transform_done",
            total_docs=n_docs,
            topics=k_topics,
            secs=self._log.segundos,
        )

        return p_zd

    def get_topics(self, top_n: int = 10) -> list[dict[str, Any]]:
        """Retorna las palabras más representativas y sus pesos P(w|z) por tópico.

        Args:
            top_n: Cantidad de palabras principales a devolver por cada tópico.

        Returns:
            Lista de diccionarios, cada uno con:
            - ``topic_id`` (int): Índice del tópico (0 .. K-1).
            - ``words`` (list[tuple[str, float]]): Palabras y pesos P(w|z)
              ordenados de mayor a menor probabilidad.

        Raises:
            RuntimeError: Si el modelo no ha sido entrenado.
        """
        self._ensure_fitted()
        assert self.phi_ is not None
        assert self.vocabulary_ is not None

        topics: list[dict[str, Any]] = []
        actual_num_topics = self.phi_.shape[0]

        for topic_idx in range(actual_num_topics):
            word_probs = self.phi_[topic_idx]
            top_word_indices = word_probs.argsort()[::-1][:top_n]
            top_words = [
                (str(self.vocabulary_[i]), float(word_probs[i]))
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
        """Serializa el modelo BDP entrenado a disco (.pkl).

        Args:
            path: Ruta del archivo donde guardar el modelo.

        Raises:
            RuntimeError: Si el modelo no ha sido entrenado.
        """
        import pickle

        self._ensure_fitted()

        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)

        state = {
            "alpha": self.alpha,
            "beta": self.beta,
            "initial_topics": self.initial_topics,
            "max_topics": self.max_topics,
            "min_biterms": self.min_biterms,
            "iterations": self.iterations,
            "top_words_m": self.top_words_m,
            "seed": self.seed,
            "vocabulary_": self.vocabulary_,
            "matrix_": self.matrix_,
            "num_topics_": self.num_topics_,
            "theta_": self.theta_,
            "phi_": self.phi_,
            "topic_counts_": self.topic_counts_,
        }
        with open(path, "wb") as f:
            pickle.dump(state, f, protocol=pickle.HIGHEST_PROTOCOL)

        self._log.info(
            "bdp_model_saved",
            path=str(path),
            topics=self.num_topics_,
        )

    @classmethod
    def load(cls, path: str | Path, log: JobLog | None = None) -> BDPModel:
        """Carga un modelo BDP previamente serializado desde disco.

        Args:
            path: Ruta del archivo del modelo (.pkl).
            log: Instancia de :class:`~lib.joblog.JobLog` del orquestador.

        Returns:
            Instancia de BDPModel lista para ``transform()`` y ``get_topics()``.

        Raises:
            FileNotFoundError: Si el archivo no existe.
        """
        import pickle

        path = Path(path)
        with open(path, "rb") as f:
            state = pickle.load(f)  # noqa: S301

        instance = cls(
            alpha=state["alpha"],
            beta=state["beta"],
            initial_topics=state["initial_topics"],
            max_topics=state["max_topics"],
            min_biterms=state["min_biterms"],
            iterations=state["iterations"],
            top_words_m=state["top_words_m"],
            seed=state["seed"],
            log=log,
        )
        instance.vocabulary_ = state["vocabulary_"]
        instance.matrix_ = state.get("matrix_")
        instance.num_topics_ = int(state["num_topics_"])
        instance.theta_ = state["theta_"]
        instance.phi_ = state["phi_"]
        instance.topic_counts_ = state.get("topic_counts_")

        instance._log.info(
            "bdp_model_loaded",
            path=str(path),
            topics=instance.num_topics_,
        )
        return instance
