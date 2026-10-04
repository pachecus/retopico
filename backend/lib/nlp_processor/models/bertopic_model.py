"""
BERTopic
========
Propósito:
----------
Implementa BERTopic (Grootendorst, 2022) sobre la interfaz `BaseTopicModel`.

BERTopic agrupa documentos por cercanía semántica: parte de un embedding por
documento, reduce su dimensión con UMAP, agrupa con HDBSCAN y describe cada grupo
con las palabras más distintivas (c-TF-IDF). Los documentos que HDBSCAN no ubica en
ningún grupo quedan en el tópico **-1**, que acá se marca como outlier.

Decisiones:
-----------
- **Los embeddings llegan calculados**, por `fit(..., embeddings=...)` y
  `transform(..., embeddings=...)`. Este modelo no los calcula ni guarda el modelo
  de embeddings: eso lo hace `ejecutar_modelo` con `lib.nlp_processor.embeddings`,
  para poder retomarlos y reutilizarlos entre corridas.
- **HDBSCAN con `prediction_data=True`**: sin eso, un modelo cargado no puede
  asignar documentos nuevos.
- **Por defecto se entrena sin textos repetidos** (`sin_duplicados`): unos pocos
  mensajes idénticos (spam, bots) forman un grupo tan denso que HDBSCAN deja todo lo
  demás en una sola masa. Cada copia recibe el tópico y el score de su ejemplar.
- **El score es la fuerza de pertenencia al grupo que da HDBSCAN** para los
  documentos con los que se entrenó (0 para los outliers). No es una distribución
  sobre tópicos como en BTM.
- **Se guarda con safetensors**, no con pickle: pesa kilobytes en vez de crecer con
  el corpus y no exige el mismo entorno para cargarlo. A cambio no guarda UMAP ni
  HDBSCAN, y un modelo cargado asigna documentos nuevos por similitud con cada
  tópico: **ese score es una similitud coseno**, no la fuerza de pertenencia del
  entrenamiento. Se avisa en el log cada vez que pasa.

Referencias:
------------
- Grootendorst, M. (2022). BERTopic: Neural topic modeling with a class-based
  TF-IDF procedure. arXiv:2203.05794.
- Librería: https://github.com/MaartenGr/BERTopic
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import TYPE_CHECKING, Any, Sequence

import numpy as np

from ..resultado import Asignaciones
from .base import BaseTopicModel

if TYPE_CHECKING:
    from lib.joblog import JobLog

# Las mismas listas de palabras que usa el paso `delete_stopwords` del
# preprocesamiento. Ese directorio no se versiona (ver .gitignore): cada entorno
# tiene que tener sus archivos.
DIRECTORIO_STOPWORDS = Path(__file__).resolve().parents[2] / "preprocessing" / "hardware"

_NOMBRE_META = "uy_meta.json"


class _SinLog:
    def info(self, _event: str, **_campos: Any) -> None: ...      # noqa: E704
    def warning(self, _event: str, **_campos: Any) -> None: ...    # noqa: E704
    def error(self, _event: str, **_campos: Any) -> None: ...      # noqa: E704

    @property
    def segundos(self) -> float:
        return 0.0


def leer_stopwords(archivo: str) -> list[str]:
    """Lee una lista de stopwords (una palabra por línea) de `DIRECTORIO_STOPWORDS`.

    Solo se acepta el nombre del archivo, no una ruta, por el mismo motivo que en
    `delete_stopwords`: un parámetro de la base no debería poder leer cualquier
    archivo del sistema.

    Raises:
        FileNotFoundError: Si el archivo no está.
    """
    ruta = DIRECTORIO_STOPWORDS / Path(archivo).name
    if not ruta.is_file():
        disponibles = sorted(p.name for p in DIRECTORIO_STOPWORDS.glob("*.txt"))
        raise FileNotFoundError(
            f"No se encontró la lista de stopwords '{Path(archivo).name}' en "
            f"{DIRECTORIO_STOPWORDS}. Disponibles: {disponibles}."
        )
    with ruta.open(encoding="utf-8") as f:
        return sorted({linea.strip().lower() for linea in f if linea.strip()})


class BERTopicModel(BaseTopicModel):
    """BERTopic adaptado a `BaseTopicModel`.

    `ejecutar_modelo` calcula los embeddings antes de llamar a `fit` y `transform`
    porque la clase declara `REQUIERE_EMBEDDINGS`.
    """

    REQUIERE_EMBEDDINGS = True
    # Se guarda en un directorio, no en un archivo.
    EXTENSION_ARTEFACTO = ""

    def __init__(
        self,
        n_neighbors: int = 15,
        n_components: int = 5,
        min_cluster_size: int = 15,
        min_samples: int | None = None,
        nr_topics: int | str | None = None,
        top_n_words: int = 10,
        min_df: int = 1,
        stopwords_archivo: str | None = None,
        seed: int | None = 42,
        cluster_selection_method: str = "eom",
        sin_duplicados: bool = True,
        log: JobLog | None = None,
    ) -> None:
        """Inicializa los hiperparámetros.

        Args:
            n_neighbors: Vecinos de UMAP. Más grande da tópicos más generales.
            n_components: Dimensiones a las que UMAP reduce los embeddings.
            min_cluster_size: Tamaño mínimo de un tópico en HDBSCAN. Es el
                hiperparámetro que más pesa en cuántos tópicos salen.
            min_samples: `min_samples` de HDBSCAN. Más grande, más outliers. `None`
                o `0` usa `min_cluster_size`.
            nr_topics: Reducir a esta cantidad de tópicos después de agrupar, o
                `"auto"`. `None` o `0` no reduce.
            top_n_words: Palabras que describen cada tópico.
            min_df: En cuántos tópicos (no mensajes) tiene que aparecer una palabra
                para ser palabra clave. Va en 1: más alto saca las palabras propias
                de cada tópico, y falla si salen menos tópicos que el valor.
            stopwords_archivo: Lista de stopwords (nombre de archivo en
                `DIRECTORIO_STOPWORDS`) que se sacan **solo de las palabras clave**,
                no del texto que se embebe. `None` o `""` no saca ninguna.
            seed: Semilla de UMAP. `None` no la fija (UMAP corre más rápido en
                paralelo, pero no es reproducible).
            cluster_selection_method: `"eom"` (los grupos más estables) o `"leaf"`
                (más tópicos y más chicos, con más mensajes sin tópico). `""` vale
                `"eom"`.
            sin_duplicados: Entrenar con un ejemplar de cada texto repetido.
            log: `JobLog` del orquestador.

        Raises:
            ValueError: Si algún valor está fuera de rango.
            FileNotFoundError: Si `stopwords_archivo` no existe.

        `0` y `""` valen lo mismo que `None` porque el formulario de instancias del
        frontend no deja un campo en nulo: manda el mínimo o un texto vacío.
        """
        min_samples = min_samples or None
        nr_topics = nr_topics or None
        stopwords_archivo = stopwords_archivo or None
        cluster_selection_method = cluster_selection_method or "eom"
        if cluster_selection_method not in ("eom", "leaf"):
            raise ValueError(
                f"cluster_selection_method tiene que ser 'eom' o 'leaf', recibió {cluster_selection_method!r}."
            )
        for nombre, valor, minimo in (
            ("n_neighbors", n_neighbors, 2), ("n_components", n_components, 1),
            ("min_cluster_size", min_cluster_size, 2), ("top_n_words", top_n_words, 1),
            ("min_df", min_df, 1),
        ):
            if valor < minimo:
                raise ValueError(f"{nombre} tiene que ser al menos {minimo}, recibió {valor}.")
        if min_samples is not None and min_samples < 1:
            raise ValueError(f"min_samples tiene que ser al menos 1, recibió {min_samples}.")
        if isinstance(nr_topics, str) and nr_topics != "auto":
            raise ValueError(f"nr_topics tiene que ser un entero, 'auto' o None, recibió {nr_topics!r}.")
        if isinstance(nr_topics, int) and nr_topics < 2:
            raise ValueError(f"nr_topics tiene que ser al menos 2, recibió {nr_topics}.")

        self.n_neighbors = n_neighbors
        self.n_components = n_components
        self.min_cluster_size = min_cluster_size
        self.min_samples = min_samples
        self.nr_topics = nr_topics
        self.top_n_words = top_n_words
        self.min_df = min_df
        self.stopwords_archivo = stopwords_archivo
        # Se lee acá y no al entrenar: si el archivo no está, que falle al arrancar.
        self._stopwords = leer_stopwords(stopwords_archivo) if stopwords_archivo else None
        self.seed = seed
        self.cluster_selection_method = cluster_selection_method
        self.sin_duplicados = bool(sin_duplicados)
        self._log: JobLog | _SinLog = log or _SinLog()

        self.model = None
        # Resultado del entrenamiento, para devolverlo en `transform` sobre los
        # mismos documentos sin recalcular (y con el mismo score).
        self._ids_fit: np.ndarray | None = None
        self._asignaciones_fit: Asignaciones | None = None

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def hiperparametros(self) -> dict[str, Any]:
        return {
            "n_neighbors": self.n_neighbors, "n_components": self.n_components,
            "min_cluster_size": self.min_cluster_size, "min_samples": self.min_samples,
            "nr_topics": self.nr_topics, "top_n_words": self.top_n_words,
            "min_df": self.min_df, "stopwords_archivo": self.stopwords_archivo,
            "seed": self.seed, "cluster_selection_method": self.cluster_selection_method,
            "sin_duplicados": self.sin_duplicados,
        }

    @staticmethod
    def _validar(texts: list[str], ids: Sequence[int] | None, embeddings: Any) -> tuple[np.ndarray, np.ndarray]:
        if not texts:
            raise ValueError("No hay documentos.")
        if embeddings is None:
            raise ValueError(
                "BERTopicModel necesita los embeddings de los documentos: "
                "pasarlos con embeddings=... (ejecutar_modelo lo hace solo)."
            )
        emb = np.asarray(embeddings, dtype=np.float32)
        if emb.ndim != 2 or emb.shape[0] != len(texts):
            raise ValueError(
                f"Los embeddings tienen forma {emb.shape} y hay {len(texts)} documentos."
            )
        ids_arr = np.arange(len(texts), dtype=np.int64) if ids is None else np.asarray(ids, dtype=np.int64)
        if len(ids_arr) != len(texts):
            raise ValueError(f"Hay {len(texts)} documentos y {len(ids_arr)} ids.")
        return emb, ids_arr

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
        if self.model is None:
            raise RuntimeError("El modelo no ha sido entrenado. Llame a fit() primero.")

    def _crear_bertopic(self):
        from bertopic import BERTopic
        from hdbscan import HDBSCAN
        from sklearn.feature_extraction.text import CountVectorizer
        from umap import UMAP

        return BERTopic(
            umap_model=UMAP(
                n_neighbors=self.n_neighbors, n_components=self.n_components,
                min_dist=0.0, metric="cosine", random_state=self.seed,
            ),
            hdbscan_model=HDBSCAN(
                min_cluster_size=self.min_cluster_size, min_samples=self.min_samples,
                metric="euclidean", cluster_selection_method=self.cluster_selection_method,
                prediction_data=True,
            ),
            vectorizer_model=CountVectorizer(stop_words=self._stopwords, min_df=self.min_df),
            nr_topics=self.nr_topics,
            top_n_words=self.top_n_words,
            calculate_probabilities=False,
            # Con "english", el valor por defecto, BERTopic borra antes de calcular
            # las palabras clave todo lo que no sea [A-Za-z0-9 ]: "peñarol" queda
            # "pearol" y "educación", "educacin". Los embeddings llegan calculados,
            # así que esto solo cambia esa limpieza.
            language="multilingual",
        )

    # ------------------------------------------------------------------
    # Interfaz BaseTopicModel
    # ------------------------------------------------------------------

    def fit(self, texts: Sequence[str], ids: Sequence[int] | None = None, **kwargs: Any) -> BERTopicModel:
        """Entrena sobre `texts` con sus embeddings (`embeddings=` en kwargs)."""
        texts_list = list(texts)
        emb, ids_arr = self._validar(texts_list, ids, kwargs.get("embeddings"))

        if self.sin_duplicados:
            unicos, ejemplar = self._sin_duplicados(texts_list)
        else:
            unicos = ejemplar = np.arange(len(texts_list), dtype=np.int64)
        if len(unicos) <= self.n_neighbors:
            raise ValueError(
                f"Hay {len(unicos)} textos distintos y n_neighbors es {self.n_neighbors}: "
                "UMAP necesita más documentos que vecinos."
            )
        if len(unicos) < len(texts_list):
            copias = np.bincount(ejemplar)
            mayor = int(copias.argmax())
            self._log.info(
                "bertopic_duplicados",
                documentos=len(texts_list), distintos=len(unicos),
                copias=len(texts_list) - len(unicos),
                grupo_mas_grande=int(copias[mayor]), ejemplo=texts_list[unicos[mayor]][:80],
            )

        self._log.info("bertopic_fit_inicio", documentos=len(texts_list), distintos=len(unicos),
                       dim=emb.shape[1], **self.hiperparametros())
        self.model = self._crear_bertopic()
        topicos_unicos, scores_unicos = self.model.fit_transform(
            [texts_list[i] for i in unicos], embeddings=emb[unicos],
        )
        topicos = np.asarray(topicos_unicos)[ejemplar]
        scores = np.asarray(scores_unicos, dtype=np.float64).reshape(-1)[ejemplar]

        self._ids_fit = ids_arr
        self._asignaciones_fit = Asignaciones(
            ids=ids_arr,
            topic_idx=np.asarray(topicos),
            # Sin calculate_probabilities, BERTopic devuelve la fuerza de
            # pertenencia de HDBSCAN: un número por documento.
            scores=np.asarray(scores, dtype=np.float64).reshape(-1),
        )
        n_outliers = int((self._asignaciones_fit.topic_idx == -1).sum())
        self._log.info(
            "bertopic_fit_completo",
            topicos=int(len(set(topicos)) - (1 if n_outliers else 0)),
            outliers=n_outliers,
            proporcion_outliers=round(n_outliers / len(texts_list), 4),
            secs=self._log.segundos,
        )
        return self

    def transform(self, texts: Sequence[str], ids: Sequence[int] | None = None, **kwargs: Any) -> Asignaciones:
        """Asigna un tópico a cada documento.

        Sobre los mismos documentos del entrenamiento devuelve el resultado del
        entrenamiento. Sobre otros, BERTopic asigna con el modelo ya ajustado
        (necesita `embeddings=`), y el score cambia de significado (ver el
        docstring del módulo).
        """
        self._ensure_fitted()
        texts_list = list(texts)
        ids_arr = np.arange(len(texts_list), dtype=np.int64) if ids is None else np.asarray(ids, dtype=np.int64)

        if self._asignaciones_fit is not None and np.array_equal(ids_arr, self._ids_fit):
            return self._asignaciones_fit

        emb, ids_arr = self._validar(texts_list, ids_arr, kwargs.get("embeddings"))
        self._log.warning(
            "bertopic_score_es_similitud",
            detalle=(
                "Documentos distintos a los del entrenamiento: el score es la similitud "
                "con el tópico, no la fuerza de pertenencia de HDBSCAN. No se puede "
                "comparar con el de un run de entrenamiento."
            ),
            documentos=len(texts_list),
        )
        topicos, scores = self.model.transform(texts_list, embeddings=emb)
        return Asignaciones(
            ids=ids_arr,
            topic_idx=np.asarray(topicos),
            scores=np.asarray(scores, dtype=np.float64).reshape(-1),
        )

    def get_topics(self, top_n: int | None = None) -> list[dict[str, Any]]:
        """Tópicos con sus palabras clave y pesos c-TF-IDF, incluido el -1 si existe.

        `top_n` por defecto es `top_n_words`: `ejecutar_modelo` llama sin argumento,
        y un 10 fijo cortaría las palabras que la instancia pidió.
        """
        if top_n is None:
            top_n = self.top_n_words
        self._ensure_fitted()
        topicos = []
        for idx, palabras in sorted(self.model.get_topics().items()):
            palabras = [(str(w), float(p)) for w, p in (palabras or [])[:top_n] if w]
            topico: dict[str, Any] = {"topic_id": int(idx), "words": palabras}
            if idx == -1:
                topico["is_outlier"] = True
                topico["name"] = "Sin tópico"
            topicos.append(topico)
        return topicos

    # ------------------------------------------------------------------
    # Serialización
    # ------------------------------------------------------------------

    def save(self, path: str | Path) -> None:
        """Guarda el modelo en el directorio `path` (safetensors + metadatos propios)."""
        self._ensure_fitted()
        path = Path(path)
        path.mkdir(parents=True, exist_ok=True)
        self.model.save(
            str(path), serialization="safetensors", save_ctfidf=True, save_embedding_model=False,
        )
        meta = {"clase": "BERTopicModel", "hiperparametros": self.hiperparametros()}
        (path / _NOMBRE_META).write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
        self._log.info("bertopic_modelo_guardado", path=str(path))

    @classmethod
    def load(cls, path: str | Path, log: JobLog | None = None) -> BERTopicModel:
        """Carga un modelo guardado con `save`. Queda listo para `transform` con
        `embeddings=` y para `get_topics`."""
        from bertopic import BERTopic

        path = Path(path)
        meta_ruta = path / _NOMBRE_META
        if not meta_ruta.is_file():
            raise FileNotFoundError(f"{path} no es un BERTopicModel guardado (falta {_NOMBRE_META}).")
        meta = json.loads(meta_ruta.read_text(encoding="utf-8"))

        # Las stopwords solo se usan al entrenar: un modelo cargado no las necesita, y
        # el archivo puede no estar en el entorno donde se infiere (el cluster).
        hiperparametros = dict(meta["hiperparametros"])
        stopwords_archivo = hiperparametros.pop("stopwords_archivo", None)
        instancia = cls(**hiperparametros, log=log)
        instancia.stopwords_archivo = stopwords_archivo
        instancia.model = BERTopic.load(str(path))
        instancia._log.info("bertopic_modelo_cargado", path=str(path))
        return instancia
