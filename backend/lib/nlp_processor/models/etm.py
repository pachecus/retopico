"""
Embedded Topic Model (ETM)
==========================
Propósito:
----------
Implementa el Embedded Topic Model (Dieng, Ruiz y Blei, 2020) sobre la interfaz
`BaseTopicModel`.

El ETM pone las palabras y los tópicos en un mismo espacio de embeddings: cada
palabra tiene un vector ρ_v y cada tópico un vector α_k, y la distribución de
palabras del tópico es β_k = softmax(ρ α_k). Las proporciones de cada documento,
θ_d, siguen una logística normal y se infieren con un encoder (un VAE): una red
que lee la bolsa de palabras del documento y da la media y la varianza de θ_d.

Es un port de la implementación de referencia de los autores (adjidieng/ETM,
licencia MIT), no una librería instalada: las que hay arrastran dependencias que
chocan con las que fija el proyecto, o su propio formato de corpus y de guardado.

Decisiones:
-----------
- **El vocabulario lo arma el modelo**, separando el texto por espacios: no
  vuelve a tokenizar lo que dejó el pipeline. `min_df`, `max_df` y `max_vocab`
  lo recortan.
- **Los documentos sin ninguna palabra del vocabulario van al tópico -1** ("Sin
  tópico", score 0). El encoder igual daría un θ para ellos, pero saldría de los
  sesgos de la red y no del texto. No entran al entrenamiento.
- **El score es θ del tópico asignado**: la proporción P(z|d), como en BTM.
- **Determinista al inferir**: θ = softmax(μ), sin muestrear.
- **Se guarda en un directorio** con los pesos en safetensors y un JSON con los
  hiperparámetros y el vocabulario: no depende de pickle ni de tener las mismas
  versiones de las librerías para cargarlo.
- **ρ se aprende con el modelo, sale de un skip-gram o de un archivo**
  (`embeddings_palabras`). El skip-gram se entrena sobre el mismo corpus antes
  del ETM, como `skipgram.py` en la referencia; el archivo son vectores
  pre-entrenados (fastText, word2vec) en `DIRECTORIO_VECTORES`. En los dos casos
  ρ queda fijo o se sigue ajustando (`entrenar_embeddings`). La ρ final se guarda
  con el modelo: inferir no necesita gensim ni el archivo.
- **torch y gensim se importan adentro de las funciones**, para que `import
  lib.nlp_processor` funcione en un entorno que solo corre BTM.

Referencias:
------------
- Dieng, A. B., Ruiz, F. J. R., & Blei, D. M. (2020). Topic Modeling in Embedding
  Spaces. Transactions of the ACL, 8, 439-453.
- Implementación de referencia: https://github.com/adjidieng/ETM
"""

from __future__ import annotations

import gzip
import json
from collections import Counter
from pathlib import Path
from typing import TYPE_CHECKING, Any, Sequence

import numpy as np

from ..resultado import Asignaciones
from .base import BaseTopicModel

if TYPE_CHECKING:
    from lib.joblog import JobLog

_NOMBRE_META = "uy_meta.json"
_NOMBRE_PESOS = "pesos.safetensors"
# Si cambia la forma de lo que se guarda, sube; `load` rechaza las que no conoce.
_VERSION_FORMATO = 1

# Las de la referencia, salvo "glu": parte la dimensión a la mitad y la segunda
# capa del encoder no la recibe (en la referencia falla igual).
ACTIVACIONES = ("relu", "tanh", "softplus", "rrelu", "leakyrelu", "elu", "selu")
OPTIMIZADORES = ("adam", "adagrad", "adadelta", "rmsprop", "asgd", "sgd")
# De dónde sale ρ: se aprende junto con el modelo, sale de un skip-gram
# entrenado sobre el mismo corpus antes del ETM, o de un archivo de vectores.
EMBEDDINGS_PALABRAS = ("aprendidos", "skipgram", "archivo")
# Qué hacer con las palabras del vocabulario que no están en el archivo.
VECTORES_FALTANTES = ("aprender", "descartar")

# Los archivos de vectores pre-entrenados. No se versiona (ver .gitignore): cada
# entorno tiene que tener los suyos, como las stopwords de lib/preprocessing.
DIRECTORIO_VECTORES = Path(__file__).resolve().parents[1] / "vectores"


def _ruta_vectores(archivo: str) -> Path:
    """La ruta de un archivo de `DIRECTORIO_VECTORES`. Solo se acepta el nombre,
    no una ruta, por el mismo motivo que en `stopwords_archivo`: un parámetro de
    la base no debería poder leer cualquier archivo del sistema.

    Raises:
        FileNotFoundError: Si el archivo no está.
    """
    ruta = DIRECTORIO_VECTORES / Path(archivo).name
    if not ruta.is_file():
        disponibles = sorted(p.name for p in DIRECTORIO_VECTORES.glob("*") if p.is_file())
        raise FileNotFoundError(
            f"No se encontró el archivo de vectores '{Path(archivo).name}' en "
            f"{DIRECTORIO_VECTORES}. Disponibles: {disponibles}."
        )
    return ruta


def leer_vectores(ruta: Path, indice: dict[str, int]) -> tuple[dict[int, np.ndarray], int, dict[str, int]]:
    """Los vectores de las palabras de `indice` en un archivo de formato texto de
    word2vec/fastText (`.vec`, o `.vec.gz` comprimido): una palabra y sus números
    por línea, separados por espacios, con o sin una primera línea "palabras
    dimensión".

    Lee el archivo en streaming y solo convierte a números las líneas de palabras
    del vocabulario: un archivo de millones de palabras no entra en memoria entero.
    Una palabra del vocabulario toma el vector de su forma exacta en el archivo
    y, si no está, el de una forma que pasada a minúsculas coincide (el pipeline
    suele pasar todo a minúsculas y los vectores de fastText distinguen
    mayúsculas). Si hay varias, la primera del archivo, que es la más frecuente.

    Returns:
        `(vectores, dimension, conteo)`: el vector de cada índice encontrado, la
        dimensión del archivo y cuántas se encontraron de forma exacta y cuántas
        en minúsculas.

    Raises:
        ValueError: Si el archivo no tiene vectores o una fila que se usa no tiene
            la dimensión del archivo.
    """
    abrir = gzip.open if ruta.name.endswith(".gz") else open
    exactas: dict[int, np.ndarray] = {}
    minusculas: dict[int, np.ndarray] = {}
    dimension: int | None = None
    with abrir(ruta, "rt", encoding="utf-8", errors="replace") as f:
        for n, linea in enumerate(f):
            partes = linea.rstrip().split(" ")
            if n == 0 and len(partes) == 2 and partes[0].isdigit() and partes[1].isdigit():
                dimension = int(partes[1])
                continue
            if len(partes) < 2:
                continue
            palabra = partes[0]
            if dimension is None:
                dimension = len(partes) - 1
            if palabra in indice:
                destino, i = exactas, indice[palabra]
            else:
                i = indice.get(palabra.lower())
                if i is None:
                    continue
                destino = minusculas
            if i in destino:
                continue
            if len(partes) - 1 != dimension:
                raise ValueError(
                    f"{ruta.name}, línea {n + 1}: '{palabra}' tiene {len(partes) - 1} números y "
                    f"el archivo es de dimensión {dimension}."
                )
            destino[i] = np.asarray(partes[1:], dtype=np.float32)
            if len(exactas) == len(indice):
                break
    if dimension is None:
        raise ValueError(f"{ruta.name} no tiene vectores.")
    vectores = {**minusculas, **exactas}
    return vectores, dimension, {"exactas": len(exactas), "minusculas": len(vectores) - len(exactas)}


class _SinLog:
    def info(self, _event: str, **_campos: Any) -> None: ...      # noqa: E704
    def warning(self, _event: str, **_campos: Any) -> None: ...    # noqa: E704
    def error(self, _event: str, **_campos: Any) -> None: ...      # noqa: E704

    @property
    def segundos(self) -> float:
        return 0.0


def _crear_red(
    vocab_size: int,
    num_topics: int,
    rho_size: int,
    t_hidden_size: int,
    theta_act: str,
    enc_drop: float,
):
    """La red del ETM. Se define acá adentro para no importar torch al importar
    el módulo."""
    import torch
    from torch import nn
    from torch.nn import functional as F

    activaciones = {
        "relu": nn.ReLU, "tanh": nn.Tanh, "softplus": nn.Softplus, "rrelu": nn.RReLU,
        "leakyrelu": nn.LeakyReLU, "elu": nn.ELU, "selu": nn.SELU,
    }

    class _RedETM(nn.Module):
        """Los mismos módulos y la misma cuenta que `ETM` en `etm.py` de la
        referencia, con los mismos nombres (así los pesos se pueden comparar)."""

        def __init__(self) -> None:
            super().__init__()
            # ρ: (V, L) en `rho.weight`. α: (K, L) en `alphas.weight`.
            self.rho = nn.Linear(rho_size, vocab_size, bias=False)
            self.alphas = nn.Linear(rho_size, num_topics, bias=False)
            self.q_theta = nn.Sequential(
                nn.Linear(vocab_size, t_hidden_size), activaciones[theta_act](),
                nn.Linear(t_hidden_size, t_hidden_size), activaciones[theta_act](),
            )
            self.mu_q_theta = nn.Linear(t_hidden_size, num_topics, bias=True)
            self.logsigma_q_theta = nn.Linear(t_hidden_size, num_topics, bias=True)
            self.t_drop = nn.Dropout(enc_drop)
            self.enc_drop = enc_drop

        def encode(self, bows_norm):
            """Media y log-varianza de θ, y la KL contra una normal estándar
            (promedio del batch)."""
            q = self.q_theta(bows_norm)
            if self.enc_drop > 0:
                q = self.t_drop(q)
            mu = self.mu_q_theta(q)
            logsigma = self.logsigma_q_theta(q)
            kl = -0.5 * torch.sum(1 + logsigma - mu.pow(2) - logsigma.exp(), dim=-1).mean()
            return mu, logsigma, kl

        def get_theta(self, bows_norm):
            mu, logsigma, kl = self.encode(bows_norm)
            if self.training:
                # Truco de reparametrización: z = μ + σ·ε.
                z = torch.randn_like(logsigma).mul_(torch.exp(0.5 * logsigma)).add_(mu)
            else:
                z = mu
            return F.softmax(z, dim=-1), kl

        def get_beta(self):
            """β: (K, V), una distribución sobre el vocabulario por tópico."""
            logit = self.alphas(self.rho.weight)          # (V, K)
            return F.softmax(logit, dim=0).transpose(1, 0)

        def forward(self, bows, bows_norm):
            """Reconstrucción y KL, cada una promediada en el batch."""
            theta, kl = self.get_theta(bows_norm)
            preds = torch.log(torch.mm(theta, self.get_beta()) + 1e-6)
            recon = -(preds * bows).sum(1).mean()
            return recon, kl

    return _RedETM()


class ETMModel(BaseTopicModel):
    """Embedded Topic Model adaptado a `BaseTopicModel`.

    `transform` devuelve `Asignaciones` (no la matriz θ) porque los documentos
    sin palabras del vocabulario van al -1. `get_topics` suma ese tópico si el
    último `transform` asignó alguno: `ejecutar_modelo` llama a `transform` antes
    que a `get_topics`.
    """

    # Se guarda en un directorio, no en un archivo.
    EXTENSION_ARTEFACTO = ""

    def __init__(
        self,
        num_topics: int = 20,
        epochs: int = 100,
        batch_size: int = 1000,
        lr: float = 0.005,
        weight_decay: float = 1.2e-6,
        optimizer: str = "adam",
        t_hidden_size: int = 800,
        theta_act: str = "relu",
        enc_drop: float = 0.0,
        clip: float = 0.0,
        rho_size: int = 300,
        min_df: int = 2,
        max_df: float = 0.7,
        max_vocab: int | None = None,
        top_n_words: int = 10,
        embeddings_palabras: str = "aprendidos",
        entrenar_embeddings: bool = False,
        skipgram_ventana: int = 4,
        skipgram_epocas: int = 50,
        skipgram_negativos: int = 10,
        skipgram_hilos: int = 1,
        vectores_archivo: str | None = None,
        vectores_faltantes: str = "aprender",
        seed: int | None = 42,
        log: JobLog | None = None,
    ) -> None:
        """Inicializa los hiperparámetros.

        Los valores por defecto son los de la implementación de referencia, salvo
        `num_topics` (20, como BTM; la referencia usa 50), `epochs` (la referencia
        usa 20) y `min_df` (la referencia usa 100 documentos, sobre artículos
        largos). Los del skip-gram son los de `skipgram.py` en la referencia, salvo
        las épocas (50, las del ejemplo de su README; su argparse dice 5) y los
        hilos (1, para que sea reproducible).

        El archivo de vectores se busca recién al entrenar: un modelo cargado para
        inferir no lo necesita, y puede no estar en el entorno donde se infiere.

        Args:
            num_topics: Cantidad de tópicos (K).
            epochs: Pasadas completas por el corpus.
            batch_size: Documentos por batch.
            lr: Learning rate.
            weight_decay: Regularización L2 del optimizador.
            optimizer: Uno de `OPTIMIZADORES`.
            t_hidden_size: Tamaño de las dos capas ocultas del encoder.
            theta_act: Activación del encoder, una de `ACTIVACIONES`.
            enc_drop: Dropout a la salida del encoder.
            clip: Norma máxima del gradiente. `0` no recorta.
            rho_size: Dimensión de los embeddings de palabras y tópicos (L).
            min_df: En cuántos documentos, como mínimo, tiene que aparecer una
                palabra para entrar al vocabulario.
            max_df: Proporción máxima de documentos en los que puede aparecer una
                palabra (en (0, 1]). Las que aparecen en casi todos no separan
                tópicos.
            max_vocab: Tope del vocabulario: las más frecuentes en el corpus.
                `None` o `0` no pone tope.
            top_n_words: Palabras que describen cada tópico.
            embeddings_palabras: De dónde sale ρ, uno de `EMBEDDINGS_PALABRAS`:
                `"aprendidos"` (se entrena junto con el modelo), `"skipgram"` (un
                word2vec skip-gram sobre los mismos textos, antes del ETM) o
                `"archivo"` (vectores pre-entrenados de `vectores_archivo`).
            entrenar_embeddings: Con `"skipgram"` o `"archivo"`, si ρ se sigue
                ajustando al entrenar el ETM (`True`) o queda fijo (`False`, como en
                el paper con embeddings pre-entrenados). Con `"aprendidos"` no se
                usa: ρ siempre se entrena.
            skipgram_ventana: Palabras de contexto a cada lado, en el skip-gram.
            skipgram_epocas: Pasadas del skip-gram por el corpus.
            skipgram_negativos: Palabras al azar que el skip-gram contrasta con
                cada par (palabra, contexto). `0` no usa muestreo negativo, y gensim
                no entrena sin él ni softmax jerárquico, así que no se acepta.
            skipgram_hilos: Hilos del skip-gram. Con `1` la misma semilla da los
                mismos vectores; con más va más rápido, pero gensim reparte el
                trabajo entre hilos en un orden que no se repite y deja de ser
                reproducible.
            vectores_archivo: Con `"archivo"`, el nombre del archivo en
                `DIRECTORIO_VECTORES` (no una ruta). Con `"archivo"`, `rho_size` es
                la dimensión del archivo, sea cual sea el valor pedido.
            vectores_faltantes: Con `"archivo"`, qué hacer con las palabras del
                vocabulario que no están en el archivo: `"aprender"` (arrancan al
                azar y se entrenan, aunque las demás queden fijas) o `"descartar"`
                (salen del vocabulario).
            seed: Semilla de torch (pesos iniciales, orden de los batches y
                muestreo) y del skip-gram. `None` no la fija.
            log: `JobLog` del orquestador.

        Raises:
            ValueError: Si algún valor está fuera de rango.

        `0` vale lo mismo que `None` en `max_vocab` (y `""` en `vectores_archivo`) porque el formulario de
        instancias del frontend no deja un campo en nulo.
        """
        max_vocab = max_vocab or None
        vectores_archivo = vectores_archivo or None
        for nombre, valor, minimo in (
            ("num_topics", num_topics, 1), ("epochs", epochs, 1), ("batch_size", batch_size, 1),
            ("t_hidden_size", t_hidden_size, 1), ("rho_size", rho_size, 1),
            ("min_df", min_df, 1), ("top_n_words", top_n_words, 1),
            ("skipgram_ventana", skipgram_ventana, 1), ("skipgram_epocas", skipgram_epocas, 1),
            ("skipgram_negativos", skipgram_negativos, 1), ("skipgram_hilos", skipgram_hilos, 1),
        ):
            if valor < minimo:
                raise ValueError(f"{nombre} tiene que ser al menos {minimo}, recibió {valor}.")
        if max_vocab is not None and max_vocab < 1:
            raise ValueError(f"max_vocab tiene que ser al menos 1, recibió {max_vocab}.")
        if lr <= 0:
            raise ValueError(f"lr tiene que ser mayor que 0, recibió {lr}.")
        for nombre, valor in (("weight_decay", weight_decay), ("clip", clip)):
            if valor < 0:
                raise ValueError(f"{nombre} no puede ser negativo, recibió {valor}.")
        if not 0 <= enc_drop < 1:
            raise ValueError(f"enc_drop tiene que estar en [0, 1), recibió {enc_drop}.")
        if not 0 < max_df <= 1:
            raise ValueError(f"max_df tiene que estar en (0, 1], recibió {max_df}.")
        for nombre, valor, validos in (
            ("optimizer", optimizer, OPTIMIZADORES), ("theta_act", theta_act, ACTIVACIONES),
            ("embeddings_palabras", embeddings_palabras, EMBEDDINGS_PALABRAS),
            ("vectores_faltantes", vectores_faltantes, VECTORES_FALTANTES),
        ):
            if valor not in validos:
                raise ValueError(f"{nombre} tiene que ser uno de {', '.join(validos)}; recibió {valor!r}.")
        if embeddings_palabras == "archivo" and vectores_archivo is None:
            raise ValueError("Con embeddings_palabras 'archivo' hace falta vectores_archivo.")

        self.num_topics = num_topics
        self.epochs = epochs
        self.batch_size = batch_size
        self.lr = lr
        self.weight_decay = weight_decay
        self.optimizer = optimizer
        self.t_hidden_size = t_hidden_size
        self.theta_act = theta_act
        self.enc_drop = enc_drop
        self.clip = clip
        self.rho_size = rho_size
        self.min_df = min_df
        self.max_df = max_df
        self.max_vocab = max_vocab
        self.top_n_words = top_n_words
        self.embeddings_palabras = embeddings_palabras
        self.entrenar_embeddings = bool(entrenar_embeddings)
        self.skipgram_ventana = skipgram_ventana
        self.skipgram_epocas = skipgram_epocas
        self.skipgram_negativos = skipgram_negativos
        self.skipgram_hilos = skipgram_hilos
        self.vectores_archivo = vectores_archivo
        self.vectores_faltantes = vectores_faltantes
        self.seed = seed
        self._log: JobLog | _SinLog = log or _SinLog()

        self.red = None
        self.vocabulario_: list[str] | None = None
        self._indice: dict[str, int] | None = None
        # Si el último `transform` mandó documentos al -1 (ver `get_topics`).
        self._hubo_sin_vocabulario = False

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def hiperparametros(self) -> dict[str, Any]:
        return {
            "num_topics": self.num_topics, "epochs": self.epochs, "batch_size": self.batch_size,
            "lr": self.lr, "weight_decay": self.weight_decay, "optimizer": self.optimizer,
            "t_hidden_size": self.t_hidden_size, "theta_act": self.theta_act,
            "enc_drop": self.enc_drop, "clip": self.clip, "rho_size": self.rho_size,
            "min_df": self.min_df, "max_df": self.max_df, "max_vocab": self.max_vocab,
            "top_n_words": self.top_n_words, "embeddings_palabras": self.embeddings_palabras,
            "entrenar_embeddings": self.entrenar_embeddings, "skipgram_ventana": self.skipgram_ventana,
            "skipgram_epocas": self.skipgram_epocas, "skipgram_negativos": self.skipgram_negativos,
            "skipgram_hilos": self.skipgram_hilos, "vectores_archivo": self.vectores_archivo,
            "vectores_faltantes": self.vectores_faltantes, "seed": self.seed,
        }

    def _ensure_fitted(self) -> None:
        if self.red is None or self.vocabulario_ is None:
            raise RuntimeError("El modelo no ha sido entrenado. Llame a fit() primero.")

    @staticmethod
    def _ids(texts: list[str], ids: Sequence[int] | None) -> np.ndarray:
        if ids is None:
            return np.arange(len(texts), dtype=np.int64)
        ids_arr = np.asarray(ids, dtype=np.int64)
        if len(ids_arr) != len(texts):
            raise ValueError(f"Hay {len(texts)} documentos y {len(ids_arr)} ids.")
        return ids_arr

    def _armar_vocabulario(self, texts: list[str]) -> list[str]:
        """Las palabras que pasan `min_df`, `max_df` y `max_vocab`, en orden
        alfabético. Mismo criterio que `CountVectorizer`: `max_df` es proporción
        de documentos y `max_vocab` se queda con las de más apariciones."""
        df: Counter[str] = Counter()
        tf: Counter[str] = Counter()
        for texto in texts:
            palabras = texto.split()
            tf.update(palabras)
            df.update(set(palabras))

        tope_df = self.max_df * len(texts)
        palabras = [w for w, n in df.items() if self.min_df <= n <= tope_df]
        if self.max_vocab is not None and len(palabras) > self.max_vocab:
            # Desempate por la palabra, para que el vocabulario no dependa del orden del corpus.
            palabras = sorted(palabras, key=lambda w: (-tf[w], w))[: self.max_vocab]
        if not palabras:
            raise ValueError(
                f"El vocabulario quedó vacío: ninguna de las {len(df)} palabras aparece en "
                f"al menos {self.min_df} documentos y en no más del {self.max_df:.0%} de "
                f"los {len(texts)}. Bajar min_df o subir max_df."
            )
        return sorted(palabras)

    def _bolsa_de_palabras(self, texts: list[str]):
        """Matriz dispersa (n_docs, V) con los conteos de las palabras del
        vocabulario. Las demás se ignoran."""
        from scipy.sparse import csr_matrix

        indptr = [0]
        columnas: list[int] = []
        conteos: list[int] = []
        for texto in texts:
            c = Counter(self._indice[w] for w in texto.split() if w in self._indice)
            columnas.extend(c.keys())
            conteos.extend(c.values())
            indptr.append(len(columnas))
        return csr_matrix(
            (np.asarray(conteos, dtype=np.float32), np.asarray(columnas, dtype=np.int64), indptr),
            shape=(len(texts), len(self.vocabulario_)),
        )

    @staticmethod
    def _batch(bolsa, filas: np.ndarray):
        """Conteos y conteos normalizados por el largo del documento, densos, de
        las filas pedidas. El encoder lee los normalizados; la reconstrucción usa
        los conteos (como `bow_norm` en la referencia)."""
        import torch

        bows = torch.from_numpy(bolsa[filas].toarray())
        return bows, bows / bows.sum(1, keepdim=True)

    def _skipgram(self, texts: list[str]) -> np.ndarray:
        """ρ inicial con un word2vec skip-gram sobre los textos, `(V, rho_size)` en
        el orden del vocabulario.

        Como `skipgram.py` en la referencia: entrena con todas las palabras del
        texto (las que no entraron al vocabulario igual sirven de contexto) y se
        queda con los vectores de las del vocabulario. Solo con `skipgram_hilos`
        en 1 la misma semilla da los mismos vectores.
        """
        from gensim.models import Word2Vec

        semilla = self.seed if self.seed is not None else int(np.random.default_rng().integers(2**31))
        self._log.info(
            "etm_skipgram_inicio", ventana=self.skipgram_ventana, epocas=self.skipgram_epocas,
            negativos=self.skipgram_negativos, hilos=self.skipgram_hilos, dimension=self.rho_size,
        )
        w2v = Word2Vec(
            sentences=[t.split() for t in texts], vector_size=self.rho_size,
            window=self.skipgram_ventana, epochs=self.skipgram_epocas, sg=1,
            negative=self.skipgram_negativos, min_count=1, workers=self.skipgram_hilos, seed=semilla,
        )
        vectores = np.stack([w2v.wv[w] for w in self.vocabulario_]).astype(np.float32)
        self._log.info("etm_skipgram_listo", palabras=len(w2v.wv), secs=self._log.segundos)
        return vectores

    def _vectores(self, ruta: Path) -> tuple[np.ndarray, np.ndarray]:
        """ρ inicial desde el archivo de vectores, `(V, dimensión)`, y qué filas
        tienen vector. Con `vectores_faltantes` en `"descartar"`, antes saca del
        vocabulario las palabras que no están (y entonces todas tienen).

        También fija `rho_size` en la dimensión del archivo.

        Raises:
            ValueError: Si ninguna palabra del vocabulario está en el archivo.
        """
        self._log.info("etm_vectores_inicio", archivo=ruta.name, vocabulario=len(self.vocabulario_))
        vectores, dimension, conteo = leer_vectores(ruta, self._indice)
        faltantes = len(self.vocabulario_) - len(vectores)
        self._log.info(
            "etm_vectores_listos", archivo=ruta.name, dimension=dimension,
            encontradas=len(vectores), **conteo, faltantes=faltantes,
            proporcion_faltante=round(faltantes / len(self.vocabulario_), 4),
            ejemplos_faltantes=[w for i, w in enumerate(self.vocabulario_) if i not in vectores][:20],
            secs=self._log.segundos,
        )
        if not vectores:
            raise ValueError(
                f"Ninguna de las {len(self.vocabulario_)} palabras del vocabulario está en "
                f"{ruta.name}: ¿es un archivo del mismo idioma que los textos?"
            )
        if dimension != self.rho_size:
            self._log.warning("etm_vectores_dimension", pedida=self.rho_size, archivo=dimension)
            self.rho_size = dimension

        if self.vectores_faltantes == "descartar" and faltantes:
            conservadas = [i for i in range(len(self.vocabulario_)) if i in vectores]
            self.vocabulario_ = [self.vocabulario_[i] for i in conservadas]
            vectores = {nuevo: vectores[viejo] for nuevo, viejo in enumerate(conservadas)}
            self._indice = {w: i for i, w in enumerate(self.vocabulario_)}
            self._log.warning("etm_vocabulario_descartado", descartadas=faltantes, quedan=len(self.vocabulario_))

        rho = np.zeros((len(self.vocabulario_), dimension), dtype=np.float32)
        conocidas = np.zeros(len(self.vocabulario_), dtype=bool)
        for i, v in vectores.items():
            rho[i] = v
            conocidas[i] = True
        return rho, conocidas

    def _crear_optimizador(self, parametros):
        from torch import optim

        if self.optimizer == "adam":
            return optim.Adam(parametros, lr=self.lr, weight_decay=self.weight_decay)
        if self.optimizer == "adagrad":
            return optim.Adagrad(parametros, lr=self.lr, weight_decay=self.weight_decay)
        if self.optimizer == "adadelta":
            return optim.Adadelta(parametros, lr=self.lr, weight_decay=self.weight_decay)
        if self.optimizer == "rmsprop":
            return optim.RMSprop(parametros, lr=self.lr, weight_decay=self.weight_decay)
        if self.optimizer == "asgd":
            return optim.ASGD(parametros, lr=self.lr, t0=0, lambd=0.0, weight_decay=self.weight_decay)
        return optim.SGD(parametros, lr=self.lr)

    def _nueva_red(self):
        return _crear_red(
            len(self.vocabulario_), self.num_topics, self.rho_size,
            self.t_hidden_size, self.theta_act, self.enc_drop,
        )

    # ------------------------------------------------------------------
    # Interfaz BaseTopicModel
    # ------------------------------------------------------------------

    def fit(self, texts: Sequence[str], ids: Sequence[int] | None = None, **kwargs: Any) -> ETMModel:
        """Arma el vocabulario y entrena el ETM sobre los textos.

        Los documentos sin ninguna palabra del vocabulario no se usan para
        entrenar (no aportan nada y su bolsa normalizada sería 0/0).

        Raises:
            ValueError: Si no hay documentos, el vocabulario queda vacío o ningún
                documento tiene palabras del vocabulario.
            RuntimeError: Si la pérdida deja de ser un número (suele ser un `lr`
                demasiado alto).
        """
        import torch

        if kwargs:
            self._log.warning("etm_fit_kwargs_ignorados", claves=sorted(kwargs))
        texts_list = list(texts)
        if not texts_list:
            raise ValueError("No hay documentos.")
        self._ids(texts_list, ids)

        # El archivo se busca antes que nada: si no está, que falle al arrancar.
        ruta_vectores = _ruta_vectores(self.vectores_archivo) if self.embeddings_palabras == "archivo" else None
        self._log.info("etm_fit_inicio", documentos=len(texts_list), **self.hiperparametros())
        self.vocabulario_ = self._armar_vocabulario(texts_list)
        self._indice = {w: i for i, w in enumerate(self.vocabulario_)}
        # ρ inicial y qué filas tienen un vector (las demás arrancan al azar).
        rho_inicial = conocidas = None
        if ruta_vectores is not None:
            rho_inicial, conocidas = self._vectores(ruta_vectores)
        bolsa = self._bolsa_de_palabras(texts_list)
        con_palabras = np.flatnonzero(bolsa.getnnz(axis=1) > 0)
        sin_palabras = len(texts_list) - len(con_palabras)
        self._log.info(
            "etm_vocabulario_listo",
            vocabulario=len(self.vocabulario_), documentos=len(texts_list),
            sin_palabras_del_vocabulario=sin_palabras,
        )
        if len(con_palabras) == 0:
            raise ValueError("Ningún documento tiene palabras del vocabulario: no hay con qué entrenar.")

        if self.embeddings_palabras == "skipgram":
            rho_inicial = self._skipgram(texts_list)
            conocidas = np.ones(len(self.vocabulario_), dtype=bool)

        n_batches = -(-len(con_palabras) // self.batch_size)
        # fork_rng: la semilla no cambia el estado global de torch de quien llama.
        with torch.random.fork_rng(devices=[]):
            if self.seed is not None:
                torch.manual_seed(self.seed)
            self.red = self._nueva_red()
            # Las filas de ρ que quedan fijas cuando son solo algunas: con
            # "archivo" y "aprender", las palabras que no estaban se entrenan.
            fijas = None
            if rho_inicial is not None:
                # Después de crear la red, para que los demás pesos iniciales sean
                # los mismos que con "aprendidos" y la misma semilla.
                rho = self.red.rho.weight
                with torch.no_grad():
                    rho[torch.from_numpy(conocidas)] = torch.from_numpy(rho_inicial[conocidas])
                if not self.entrenar_embeddings:
                    if conocidas.all():
                        rho.requires_grad_(False)
                    else:
                        fijas = torch.from_numpy(conocidas)
                        valores_fijos = rho.detach()[fijas].clone()
                        # Sin gradiente en las filas fijas, para que no cuenten en `clip`.
                        rho.register_hook(lambda g: g.masked_fill(fijas.unsqueeze(1), 0.0))
            optimizador = self._crear_optimizador([p for p in self.red.parameters() if p.requires_grad])
            self._log.info(
                "etm_entrenamiento_inicio",
                documentos=len(con_palabras), batches_por_epoca=n_batches, epocas=self.epochs,
            )
            self.red.train()
            for epoca in range(1, self.epochs + 1):
                orden = con_palabras[torch.randperm(len(con_palabras)).numpy()]
                suma_recon = suma_kl = 0.0
                for inicio in range(0, len(orden), self.batch_size):
                    bows, bows_norm = self._batch(bolsa, orden[inicio:inicio + self.batch_size])
                    optimizador.zero_grad()
                    recon, kl = self.red(bows, bows_norm)
                    perdida = recon + kl
                    if not torch.isfinite(perdida):
                        raise RuntimeError(
                            f"La pérdida del ETM dejó de ser un número en la época {epoca}. "
                            f"Suele pasar con un lr demasiado alto (es {self.lr})."
                        )
                    perdida.backward()
                    if self.clip > 0:
                        torch.nn.utils.clip_grad_norm_(self.red.parameters(), self.clip)
                    optimizador.step()
                    if fijas is not None:
                        # El weight decay y el momento de Adam las moverían igual,
                        # aunque su gradiente sea cero: se vuelven a su valor.
                        with torch.no_grad():
                            self.red.rho.weight[fijas] = valores_fijos
                    suma_recon += recon.item()
                    suma_kl += kl.item()
                self._log.info(
                    "etm_epoca",
                    epoca=epoca, epocas=self.epochs,
                    recon=round(suma_recon / n_batches, 4), kl=round(suma_kl / n_batches, 4),
                    perdida=round((suma_recon + suma_kl) / n_batches, 4),
                )
        self.red.eval()
        self._log.info("etm_fit_completo", secs=self._log.segundos)
        return self

    def theta(self, texts: Sequence[str]) -> np.ndarray:
        """θ de cada documento, `(n_docs, K)`. Las filas de los documentos sin
        palabras del vocabulario quedan en 0."""
        import torch

        self._ensure_fitted()
        texts_list = list(texts)
        bolsa = self._bolsa_de_palabras(texts_list)
        theta = np.zeros((len(texts_list), self.num_topics), dtype=np.float64)
        con_palabras = np.flatnonzero(bolsa.getnnz(axis=1) > 0)
        self.red.eval()
        with torch.no_grad():
            for inicio in range(0, len(con_palabras), self.batch_size):
                filas = con_palabras[inicio:inicio + self.batch_size]
                _, bows_norm = self._batch(bolsa, filas)
                theta[filas] = self.red.get_theta(bows_norm)[0].numpy()
        return theta

    def transform(self, texts: Sequence[str], ids: Sequence[int] | None = None, **kwargs: Any) -> Asignaciones:
        """El tópico de mayor θ de cada documento, con ese θ como score. Los que
        no tienen palabras del vocabulario van al -1 con score 0."""
        if kwargs:
            self._log.warning("etm_transform_kwargs_ignorados", claves=sorted(kwargs))
        self._ensure_fitted()
        texts_list = list(texts)
        if not texts_list:
            raise ValueError("No hay documentos.")
        ids_arr = self._ids(texts_list, ids)

        theta = self.theta(texts_list)
        sin_palabras = theta.sum(axis=1) == 0
        topicos = np.where(sin_palabras, -1, theta.argmax(axis=1))
        scores = np.where(sin_palabras, 0.0, theta.max(axis=1))
        self._hubo_sin_vocabulario = bool(sin_palabras.any())
        if self._hubo_sin_vocabulario:
            self._log.warning(
                "etm_docs_sin_vocabulario",
                documentos=int(sin_palabras.sum()), total=len(texts_list),
                detalle="No tienen ninguna palabra del vocabulario: quedan en el tópico -1.",
            )
        self._log.info("etm_transform_completo", documentos=len(texts_list), secs=self._log.segundos)
        return Asignaciones(ids=ids_arr, topic_idx=topicos, scores=scores)

    def beta(self) -> np.ndarray:
        """β, `(K, V)`: la distribución de palabras de cada tópico."""
        import torch

        self._ensure_fitted()
        with torch.no_grad():
            return self.red.get_beta().numpy().astype(np.float64)

    def get_topics(self, top_n: int | None = None) -> list[dict[str, Any]]:
        """Tópicos con sus palabras más probables y su peso β (P(w|z)).

        Suma el -1 ("Sin tópico", sin palabras) si el último `transform` mandó
        documentos ahí. `top_n` por defecto es `top_n_words`.
        """
        if top_n is None:
            top_n = self.top_n_words
        beta = self.beta()
        topicos: list[dict[str, Any]] = []
        if self._hubo_sin_vocabulario:
            topicos.append({"topic_id": -1, "words": [], "is_outlier": True, "name": "Sin tópico"})
        for k, fila in enumerate(beta):
            mejores = np.argsort(fila)[::-1][:top_n]
            topicos.append({
                "topic_id": k,
                "words": [(self.vocabulario_[i], float(fila[i])) for i in mejores],
            })
        return topicos

    # ------------------------------------------------------------------
    # Serialización
    # ------------------------------------------------------------------

    def save(self, path: str | Path) -> None:
        """Guarda el modelo en el directorio `path`: los pesos en safetensors y
        los hiperparámetros y el vocabulario en JSON."""
        from safetensors.torch import save_file

        self._ensure_fitted()
        path = Path(path)
        path.mkdir(parents=True, exist_ok=True)
        pesos = {k: v.detach().contiguous() for k, v in self.red.state_dict().items()}
        save_file(pesos, str(path / _NOMBRE_PESOS))
        meta = {
            "clase": "ETMModel", "formato": _VERSION_FORMATO,
            "hiperparametros": self.hiperparametros(), "vocabulario": self.vocabulario_,
        }
        (path / _NOMBRE_META).write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
        self._log.info("etm_modelo_guardado", path=str(path))

    @classmethod
    def load(cls, path: str | Path, log: JobLog | None = None) -> ETMModel:
        """Carga un modelo guardado con `save`, listo para `transform` y
        `get_topics`.

        Raises:
            FileNotFoundError: Si `path` no es un ETM guardado.
            ValueError: Si se guardó con un formato que esta versión no conoce.
        """
        from safetensors.torch import load_file

        path = Path(path)
        meta_ruta = path / _NOMBRE_META
        if not meta_ruta.is_file() or not (path / _NOMBRE_PESOS).is_file():
            raise FileNotFoundError(f"{path} no es un ETMModel guardado (faltan {_NOMBRE_META} o {_NOMBRE_PESOS}).")
        meta = json.loads(meta_ruta.read_text(encoding="utf-8"))
        if meta.get("clase") != "ETMModel" or meta.get("formato") != _VERSION_FORMATO:
            raise ValueError(
                f"{path} es un {meta.get('clase')!r} con formato {meta.get('formato')!r}; "
                f"se esperaba un ETMModel con formato {_VERSION_FORMATO}."
            )

        instancia = cls(**meta["hiperparametros"], log=log)
        instancia.vocabulario_ = list(meta["vocabulario"])
        instancia._indice = {w: i for i, w in enumerate(instancia.vocabulario_)}
        instancia.red = instancia._nueva_red()
        instancia.red.load_state_dict(load_file(str(path / _NOMBRE_PESOS)))
        instancia.red.eval()
        instancia._log.info("etm_modelo_cargado", path=str(path))
        return instancia
