"""
GSDMM
=====
Propósito:
----------
Implementa GSDMM (Gibbs Sampling Dirichlet Multinomial Mixture, Yin y Wang, 2014)
sobre la interfaz `BaseTopicModel`.

GSDMM supone que cada documento tiene **un solo tópico**, no una mezcla como LDA:
en textos cortos (un comentario, un tweet) casi siempre es así, y suponerlo evita
la escasez de co-ocurrencias que sufre LDA. Se muestrea con Gibbs colapsado: en
cada iteración, cada documento se cambia al cluster que tiene más documentos (vía
`alpha`) y palabras más parecidas a las suyas (vía `beta`). Es el "Movie Group
Process" del paper.

Decisiones:
-----------
- **`num_topics` es una cota, no la cantidad final.** Los clusters empiezan todos
  con documentos y la mayoría se vacía en las primeras iteraciones. Solo se
  devuelven los que terminan con documentos, renumerados por tamaño (0 es el más
  grande).
- **Implementación propia en numpy**, sin dependencias. La librería de la
  implementación de referencia (rwalk) no está en PyPI, y `tweetopic` exige una
  versión de scikit-learn incompatible con la de BERTopic.
- **El score es p(z|d)**: la probabilidad condicional del cluster asignado, con el
  documento sacado de los conteos y renormalizada sobre los clusters no vacíos. En
  el entrenamiento, el cluster es el del último barrido de Gibbs, que no siempre
  es el más probable.
- **Los documentos sin palabras van al tópico -1** ("Sin tópico"): no participan
  del muestreo, y en la inferencia se ignoran las palabras fuera del vocabulario.
  Si no, GSDMM los mandaría al cluster más grande solo por su tamaño.
- **Se guarda con pickle**, pero solo arrays de numpy, listas y números: no hay
  ningún objeto de una librería que exija las mismas versiones para cargarlo.

Referencias:
------------
- Yin, J., & Wang, J. (2014). A Dirichlet Multinomial Mixture Model-based Approach
  for Short Text Clustering. In KDD '14.
- Implementación original (Java): https://github.com/jackyin12/GSDMM
- Implementación en Python: https://github.com/rwalk/gsdmm
"""

from __future__ import annotations

import itertools
import pickle
from pathlib import Path
from typing import TYPE_CHECKING, Any, Sequence

import numpy as np

from ..resultado import Asignaciones
from .base import BaseTopicModel

if TYPE_CHECKING:
    from lib.joblog import JobLog

# Cambia si cambia lo que guarda `save`: un artefacto de otra versión no se carga.
_VERSION_ARTEFACTO = 1


class _SinLog:
    def info(self, _event: str, **_campos: Any) -> None: ...      # noqa: E704
    def warning(self, _event: str, **_campos: Any) -> None: ...    # noqa: E704
    def error(self, _event: str, **_campos: Any) -> None: ...      # noqa: E704

    @property
    def segundos(self) -> float:
        return 0.0


class _Corpus:
    """Los documentos como índices del vocabulario, en el formato que usa el muestreo.

    Por documento `d` (de 0 a `n - 1`):
    - `palabras[inicio[d]:inicio[d + 1]]` y `cuentas[...]`: sus palabras distintas y
      cuántas veces aparece cada una (N_d^w). Es lo que se suma y se resta de los
      conteos del cluster.
    - `fichas[inicio_f[d]:inicio_f[d + 1]]` y `repeticion[...]`: una entrada por
      aparición, y cuántas veces apareció ya esa palabra en el documento (0, 1, …).
      Es lo que necesita el producto sobre j de la condicional.
    - `largo[d]`: sus palabras en total (N_d).
    """

    def __init__(self, docs: list[list[int]]) -> None:
        # Todo el corpus de una vez y no documento por documento: con 94 mil
        # mensajes, un `np.unique` por documento tardaba 30 s, más que 5 barridos.
        largo = np.fromiter((len(doc) for doc in docs), dtype=np.int64, count=len(docs))
        total = int(largo.sum())
        palabra = np.fromiter(itertools.chain.from_iterable(docs), dtype=np.int64, count=total)
        doc_de = np.repeat(np.arange(len(docs), dtype=np.int64), largo)

        # Dentro de cada documento, sus palabras ordenadas y juntas: cada racha de
        # una misma palabra es una palabra distinta con su cantidad de apariciones.
        orden = np.lexsort((palabra, doc_de))
        self.fichas = palabra[orden]
        nueva = np.ones(total, dtype=bool)
        nueva[1:] = (self.fichas[1:] != self.fichas[:-1]) | (doc_de[1:] != doc_de[:-1])
        comienzo = np.flatnonzero(nueva)

        self.palabras = self.fichas[comienzo]
        self.cuentas = np.diff(np.append(comienzo, total))
        self.repeticion = (np.arange(total) - np.repeat(comienzo, self.cuentas)).astype(np.float64)
        distintas = np.bincount(doc_de[comienzo], minlength=len(docs))
        self.inicio = np.concatenate([[0], np.cumsum(distintas)]).astype(np.int64)
        self.inicio_f = np.concatenate([[0], np.cumsum(largo)]).astype(np.int64)
        self.largo = largo

    def __len__(self) -> int:
        return len(self.largo)

    def palabras_de(self, d: int) -> tuple[np.ndarray, np.ndarray]:
        a, b = self.inicio[d], self.inicio[d + 1]
        return self.palabras[a:b], self.cuentas[a:b]

    def fichas_de(self, d: int) -> tuple[np.ndarray, np.ndarray]:
        a, b = self.inicio_f[d], self.inicio_f[d + 1]
        return self.fichas[a:b], self.repeticion[a:b]


class GSDMMModel(BaseTopicModel):
    """GSDMM adaptado a `BaseTopicModel`."""

    def __init__(
        self,
        num_topics: int = 40,
        alpha: float = 0.1,
        beta: float = 0.1,
        iterations: int = 30,
        top_n_words: int = 10,
        seed: int | None = 42,
        sin_duplicados: bool = False,
        log: JobLog | None = None,
    ) -> None:
        """Inicializa los hiperparámetros.

        Args:
            num_topics: K, la cantidad máxima de clusters. Los que quedan vacíos no
                se devuelven, así que conviene que sobre.
            alpha: Prior de Dirichlet del tamaño de los clusters. Más alto, más
                chance de que un documento vaya a un cluster chico o vacío.
            beta: Prior de Dirichlet de las palabras. Más bajo, clusters más
                homogéneos y, en general, más clusters.
            iterations: Barridos de Gibbs sobre todo el corpus.
            top_n_words: Palabras que describen cada tópico.
            seed: Semilla de la inicialización y del muestreo. `None` no la fija.
            sin_duplicados: Entrenar con un ejemplar de cada texto repetido; cada
                copia recibe el tópico y el score de su ejemplar.
            log: `JobLog` del orquestador.

        Raises:
            ValueError: Si algún valor está fuera de rango.
        """
        for nombre, valor in (("num_topics", num_topics), ("iterations", iterations),
                              ("top_n_words", top_n_words)):
            if valor < 1:
                raise ValueError(f"{nombre} tiene que ser al menos 1, recibió {valor}.")
        for nombre, valor in (("alpha", alpha), ("beta", beta)):
            if not valor > 0:
                raise ValueError(f"{nombre} tiene que ser mayor que 0, recibió {valor}.")

        self.num_topics = int(num_topics)
        self.alpha = float(alpha)
        self.beta = float(beta)
        self.iterations = int(iterations)
        self.top_n_words = int(top_n_words)
        self.seed = seed
        self.sin_duplicados = bool(sin_duplicados)
        self._log: JobLog | _SinLog = log or _SinLog()

        # Estado entrenado, con los clusters ya renumerados (k = los no vacíos).
        self.vocabulario_: list[str] | None = None
        self._indice: dict[str, int] | None = None
        self.n_wz_: np.ndarray | None = None   # (V, k) apariciones de cada palabra en cada cluster
        self.n_z_: np.ndarray | None = None    # (k,) palabras de cada cluster
        self.m_z_: np.ndarray | None = None    # (k,) documentos de cada cluster

        # Resultado del entrenamiento, para devolverlo en `transform` sobre los
        # mismos documentos sin recalcular.
        self._ids_fit: np.ndarray | None = None
        self._asignaciones_fit: Asignaciones | None = None
        # Si el último `fit` o `transform` mandó documentos al -1 (ver `get_topics`).
        self._hubo_sin_vocabulario = False

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def hiperparametros(self) -> dict[str, Any]:
        return {
            "num_topics": self.num_topics, "alpha": self.alpha, "beta": self.beta,
            "iterations": self.iterations, "top_n_words": self.top_n_words,
            "seed": self.seed, "sin_duplicados": self.sin_duplicados,
        }

    @staticmethod
    def _ids(texts: list[str], ids: Sequence[int] | None) -> np.ndarray:
        ids_arr = np.arange(len(texts), dtype=np.int64) if ids is None else np.asarray(ids, dtype=np.int64)
        if len(ids_arr) != len(texts):
            raise ValueError(f"Hay {len(texts)} documentos y {len(ids_arr)} ids.")
        return ids_arr

    @staticmethod
    def _sin_duplicados(texts: list[str]) -> tuple[np.ndarray, np.ndarray]:
        """`(unicos, ejemplar)`: el primer índice de cada texto distinto y, por
        documento, cuál de ellos es el suyo. No distingue mayúsculas ni espacios."""
        posicion: dict[str, int] = {}
        unicos: list[int] = []
        ejemplar = np.empty(len(texts), dtype=np.int64)
        for i, texto in enumerate(texts):
            clave = " ".join(texto.lower().split())
            if clave not in posicion:
                posicion[clave] = len(unicos)
                unicos.append(i)
            ejemplar[i] = posicion[clave]
        return np.asarray(unicos, dtype=np.int64), ejemplar

    def _ensure_fitted(self) -> None:
        if self.n_wz_ is None:
            raise RuntimeError("El modelo no ha sido entrenado. Llame a fit() primero.")

    def _log_condicional(
        self,
        fichas: np.ndarray,
        repeticion: np.ndarray,
        m_z: np.ndarray,
        n_z: np.ndarray,
        n_wz: np.ndarray,
    ) -> np.ndarray:
        """Logaritmo de la condicional de GSDMM (ecuación 4 del paper) para un
        documento, en cada cluster, sin normalizar. Los conteos no tienen que
        incluir al documento.

        Se omite el denominador del primer factor (D - 1 + Kα): no depende del
        cluster y se cae al normalizar.
        """
        V = n_wz.shape[0]
        largo = len(fichas)
        lp = np.log(m_z + self.alpha)
        # Producto sobre las palabras y sus repeticiones: (n_z^w + β + j - 1).
        lp += np.log(n_wz[fichas] + (self.beta + repeticion)[:, None]).sum(axis=0)
        # Producto sobre las N_d palabras: (n_z + Vβ + i - 1).
        lp -= np.log(n_z[None, :] + (V * self.beta + np.arange(largo, dtype=np.float64))[:, None]).sum(axis=0)
        return lp

    @staticmethod
    def _normalizar(lp: np.ndarray) -> np.ndarray:
        p = np.exp(lp - lp.max())
        return p / p.sum()

    # ------------------------------------------------------------------
    # Interfaz BaseTopicModel
    # ------------------------------------------------------------------

    def fit(self, texts: Sequence[str], ids: Sequence[int] | None = None, **kwargs: Any) -> GSDMMModel:
        """Entrena con Gibbs colapsado sobre los textos limpios.

        Raises:
            ValueError: Si no hay documentos, ninguno tiene palabras, o `ids` no
                coincide en largo con `texts`.
        """
        if kwargs:
            self._log.warning("gsdmm_fit_kwargs_ignorados", claves=sorted(kwargs))

        texts_list = list(texts)
        if not texts_list:
            raise ValueError("No hay documentos.")
        ids_arr = self._ids(texts_list, ids)
        self._log.info("gsdmm_init", documentos=len(texts_list), **self.hiperparametros())

        if self.sin_duplicados:
            unicos, ejemplar = self._sin_duplicados(texts_list)
        else:
            unicos = ejemplar = np.arange(len(texts_list), dtype=np.int64)
        if len(unicos) < len(texts_list):
            copias = np.bincount(ejemplar)
            mayor = int(copias.argmax())
            self._log.info(
                "gsdmm_duplicados",
                documentos=len(texts_list), distintos=len(unicos),
                copias=len(texts_list) - len(unicos),
                grupo_mas_grande=int(copias[mayor]), ejemplo=texts_list[unicos[mayor]][:80],
            )

        # Vocabulario en orden de aparición, y cada texto distinto como índices.
        indice: dict[str, int] = {}
        docs: list[list[int]] = []
        for i in unicos:
            docs.append([indice.setdefault(w, len(indice)) for w in texts_list[i].split()])
        if not indice:
            raise ValueError("Ningún documento tiene palabras: no hay nada que agrupar.")

        # Los documentos sin palabras no participan del muestreo (ver el módulo).
        con_palabras = np.asarray([len(doc) > 0 for doc in docs])
        corpus = _Corpus([doc for doc in docs if doc])
        V, K, D = len(indice), self.num_topics, len(corpus)
        self._log.info(
            "gsdmm_vocabulario_listo",
            vocabulario=V, documentos=D, sin_palabras=int((~con_palabras).sum()),
        )

        z, m_z, n_z, n_wz = self._muestrear(corpus, V, K)
        # Tarda más o menos un barrido: sin esta línea, el progreso del run
        # mostraría el muestreo terminado mientras se calculan los scores.
        self._log.info("gsdmm_scores_inicio", documentos=D, clusters=int((m_z > 0).sum()))
        k, mapa, scores = self._cerrar(corpus, z, m_z, n_z, n_wz)

        # De vuelta a un resultado por texto distinto, con -1 para los sin palabras,
        # y de ahí a uno por documento.
        topico_unico = np.full(len(docs), -1, dtype=np.int64)
        score_unico = np.zeros(len(docs), dtype=np.float64)
        topico_unico[con_palabras] = mapa[z]
        score_unico[con_palabras] = scores

        self.vocabulario_ = list(indice)
        self._indice = indice
        # `orden[nuevo]` es el cluster original de cada cluster renumerado.
        orden = np.empty(k, dtype=np.int64)
        orden[mapa[mapa >= 0]] = np.flatnonzero(mapa >= 0)
        self.n_wz_ = n_wz[:, orden].copy()
        self.n_z_ = n_z[orden].copy()
        self.m_z_ = m_z[orden].copy()

        self._ids_fit = ids_arr
        self._asignaciones_fit = Asignaciones(
            ids=ids_arr, topic_idx=topico_unico[ejemplar], scores=score_unico[ejemplar],
        )
        self._hubo_sin_vocabulario = bool((self._asignaciones_fit.topic_idx == -1).any())
        if self._hubo_sin_vocabulario:
            self._log.warning(
                "gsdmm_sin_vocabulario",
                documentos=int((self._asignaciones_fit.topic_idx == -1).sum()),
                detalle="No tienen ninguna palabra: quedan en el tópico -1.",
            )
        self._log.info(
            "gsdmm_fit_completo",
            topicos=k, num_topics=K,
            sin_topico=int((self._asignaciones_fit.topic_idx == -1).sum()),
            secs=self._log.segundos,
        )
        return self

    def _muestrear(self, corpus: _Corpus, V: int, K: int) -> tuple[np.ndarray, ...]:
        """Inicializa al azar y hace `iterations` barridos de Gibbs. Devuelve el
        estado final `(z, m_z, n_z, n_wz)`, con los K clusters originales."""
        rng = np.random.default_rng(self.seed)
        D = len(corpus)

        # Conteos en float: entran directo en la condicional sin convertirse en
        # cada documento. Son enteros exactos mientras no pasen de 2^53.
        z = rng.integers(0, K, size=D)
        m_z = np.bincount(z, minlength=K).astype(np.float64)
        n_z = np.bincount(z, weights=corpus.largo, minlength=K).astype(np.float64)
        n_wz = np.zeros((V, K), dtype=np.float64)
        np.add.at(n_wz, (corpus.palabras, np.repeat(z, np.diff(corpus.inicio))), corpus.cuentas)

        for it in range(1, self.iterations + 1):
            azar = rng.random(D)
            cambios = 0
            for d in range(D):
                palabras, cuentas = corpus.palabras_de(d)
                fichas, repeticion = corpus.fichas_de(d)
                largo = corpus.largo[d]

                viejo = z[d]
                m_z[viejo] -= 1
                n_z[viejo] -= largo
                n_wz[palabras, viejo] -= cuentas

                acumulada = np.cumsum(self._normalizar(self._log_condicional(fichas, repeticion, m_z, n_z, n_wz)))
                # El `min` cubre un azar que, por redondeo, cae justo sobre el final.
                nuevo = min(int(np.searchsorted(acumulada, azar[d] * acumulada[-1], side="right")), K - 1)

                z[d] = nuevo
                m_z[nuevo] += 1
                n_z[nuevo] += largo
                n_wz[palabras, nuevo] += cuentas
                cambios += int(nuevo != viejo)

            self._log.info(
                "gsdmm_iteracion",
                iteracion=it, iteraciones=self.iterations, cambios=cambios,
                clusters=int((m_z > 0).sum()), secs=self._log.segundos,
            )
        return z, m_z, n_z, n_wz

    def _cerrar(
        self,
        corpus: _Corpus,
        z: np.ndarray,
        m_z: np.ndarray,
        n_z: np.ndarray,
        n_wz: np.ndarray,
    ) -> tuple[int, np.ndarray, np.ndarray]:
        """Renumera los clusters no vacíos por tamaño y calcula el score de cada
        documento.

        Devuelve `(k, mapa, scores)`: cuántos clusters quedan, `mapa[original]` =
        su número nuevo (-1 si quedó vacío), y p(z|d) del cluster de cada documento.
        """
        K = len(m_z)
        vivos = np.flatnonzero(m_z > 0)
        # Por tamaño, de mayor a menor; a igual tamaño, por número original.
        vivos = vivos[np.lexsort((vivos, -m_z[vivos]))]
        mapa = np.full(K, -1, dtype=np.int64)
        mapa[vivos] = np.arange(len(vivos))

        scores = np.empty(len(corpus), dtype=np.float64)
        for d in range(len(corpus)):
            palabras, cuentas = corpus.palabras_de(d)
            fichas, repeticion = corpus.fichas_de(d)
            propio = z[d]
            # La condicional se calcula con el documento fuera de los conteos,
            # como en el muestreo, pero sobre los clusters que quedaron.
            m_z[propio] -= 1
            n_z[propio] -= corpus.largo[d]
            n_wz[palabras, propio] -= cuentas
            # Sobre los K y después los vivos: cada cluster se calcula por separado,
            # y `n_wz[:, vivos]` copiaría la matriz entera en cada documento.
            lp = self._log_condicional(fichas, repeticion, m_z, n_z, n_wz)[vivos]
            m_z[propio] += 1
            n_z[propio] += corpus.largo[d]
            n_wz[palabras, propio] += cuentas
            scores[d] = self._normalizar(lp)[mapa[propio]]
        return len(vivos), mapa, scores

    def transform(self, texts: Sequence[str], ids: Sequence[int] | None = None, **kwargs: Any) -> Asignaciones:
        """Asigna un tópico a cada documento.

        Sobre los mismos documentos del entrenamiento devuelve el resultado del
        entrenamiento. Sobre otros, el cluster de mayor p(z|d) con los conteos
        entrenados, ignorando las palabras fuera del vocabulario; los que no tienen
        ninguna palabra conocida van al -1 con score 0.
        """
        if kwargs:
            self._log.warning("gsdmm_transform_kwargs_ignorados", claves=sorted(kwargs))
        self._ensure_fitted()
        texts_list = list(texts)
        if not texts_list:
            raise ValueError("No hay documentos.")
        ids_arr = self._ids(texts_list, ids)

        if self._asignaciones_fit is not None and np.array_equal(ids_arr, self._ids_fit):
            self._hubo_sin_vocabulario = bool((self._asignaciones_fit.topic_idx == -1).any())
            return self._asignaciones_fit

        docs = [[self._indice[w] for w in t.split() if w in self._indice] for t in texts_list]
        con_palabras = np.asarray([len(doc) > 0 for doc in docs])
        corpus = _Corpus([doc for doc in docs if doc])

        topicos = np.full(len(texts_list), -1, dtype=np.int64)
        scores = np.zeros(len(texts_list), dtype=np.float64)
        elegidos = np.empty(len(corpus), dtype=np.int64)
        probs = np.empty(len(corpus), dtype=np.float64)
        for d in range(len(corpus)):
            fichas, repeticion = corpus.fichas_de(d)
            p = self._normalizar(self._log_condicional(fichas, repeticion, self.m_z_, self.n_z_, self.n_wz_))
            elegidos[d] = int(p.argmax())
            probs[d] = p[elegidos[d]]
        topicos[con_palabras] = elegidos
        scores[con_palabras] = probs

        self._hubo_sin_vocabulario = bool((~con_palabras).any())
        if self._hubo_sin_vocabulario:
            self._log.warning(
                "gsdmm_sin_vocabulario",
                documentos=int((~con_palabras).sum()),
                detalle="No tienen ninguna palabra del vocabulario: quedan en el tópico -1.",
            )
        self._log.info("gsdmm_transform_completo", documentos=len(texts_list), secs=self._log.segundos)
        return Asignaciones(ids=ids_arr, topic_idx=topicos, scores=scores)

    def get_topics(self, top_n: int | None = None) -> list[dict[str, Any]]:
        """Los clusters con documentos, con sus palabras más probables y su peso
        φ = (n_z^w + β) / (n_z + Vβ), un P(w|z) como el de BTM.

        Suma el -1 ("Sin tópico", sin palabras) si el último `fit` o `transform`
        mandó documentos ahí. `top_n` por defecto es `top_n_words`.
        """
        if top_n is None:
            top_n = self.top_n_words
        self._ensure_fitted()
        V = self.n_wz_.shape[0]
        phi = (self.n_wz_ + self.beta) / (self.n_z_ + V * self.beta)

        topicos: list[dict[str, Any]] = []
        if self._hubo_sin_vocabulario:
            topicos.append({"topic_id": -1, "words": [], "is_outlier": True, "name": "Sin tópico"})
        for k in range(phi.shape[1]):
            # Orden estable: a igual peso, la palabra que apareció primero.
            mejores = np.argsort(-phi[:, k], kind="stable")[:top_n]
            topicos.append({
                "topic_id": k,
                "words": [(self.vocabulario_[i], float(phi[i, k])) for i in mejores],
            })
        return topicos

    # ------------------------------------------------------------------
    # Serialización
    # ------------------------------------------------------------------

    def save(self, path: str | Path) -> None:
        """Guarda el modelo entrenado en un `.pkl`: conteos, vocabulario e
        hiperparámetros, sin objetos de ninguna librería."""
        self._ensure_fitted()
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        estado = {
            "version": _VERSION_ARTEFACTO,
            "hiperparametros": self.hiperparametros(),
            "vocabulario": self.vocabulario_,
            # Enteros en disco (en memoria son float, ver `_muestrear`): pesa la mitad.
            "n_wz": self.n_wz_.astype(np.int32),
            "n_z": self.n_z_.astype(np.int64),
            "m_z": self.m_z_.astype(np.int64),
        }
        with open(path, "wb") as f:
            pickle.dump(estado, f, protocol=pickle.HIGHEST_PROTOCOL)
        self._log.info("gsdmm_modelo_guardado", path=str(path))

    @classmethod
    def load(cls, path: str | Path, log: JobLog | None = None) -> GSDMMModel:
        """Carga un modelo guardado con `save`. Queda listo para `transform` y
        `get_topics`."""
        path = Path(path)
        with open(path, "rb") as f:
            estado = pickle.load(f)  # noqa: S301
        if not isinstance(estado, dict) or estado.get("version") != _VERSION_ARTEFACTO:
            raise ValueError(f"{path} no es un GSDMMModel guardado (o es de otra versión).")

        instancia = cls(**estado["hiperparametros"], log=log)
        instancia.vocabulario_ = list(estado["vocabulario"])
        instancia._indice = {w: i for i, w in enumerate(instancia.vocabulario_)}
        instancia.n_wz_ = np.asarray(estado["n_wz"], dtype=np.float64)
        instancia.n_z_ = np.asarray(estado["n_z"], dtype=np.float64)
        instancia.m_z_ = np.asarray(estado["m_z"], dtype=np.float64)
        instancia._log.info("gsdmm_modelo_cargado", path=str(path))
        return instancia
