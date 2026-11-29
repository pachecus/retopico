"""
Clase Base Abstracta para Modelos de Tópicos
============================================
Propósito:
----------
Define el contrato estándar (Strategy Pattern) que deben cumplir todos los
modelos de modelado de tópicos en la plataforma (BTM, BERTopic, LDA, etc.).

Al respetar esta interfaz, el orquestador de procesamiento puede interactuar
con cualquier modelo de forma polimórfica sin acoplarse a los detalles internos
de cada algoritmo.
"""

from abc import ABC, abstractmethod
from typing import Any, Sequence


class _SinLog:
    """Stub silencioso que absorbe llamadas cuando no se inyecta un `JobLog`.

    Es el de todos los modelos: tiene la misma interfaz pública de `JobLog`
    (info/warning/error y `segundos`), para que el código interno no necesite
    `if self._log:` en cada línea. No tiene estado, así que alcanza con una sola
    instancia (`sin_log`), y nunca se guarda en el artefacto de un modelo.
    """

    def info(self, _event: str, **_campos: Any) -> None: ...      # noqa: E704
    def warning(self, _event: str, **_campos: Any) -> None: ...    # noqa: E704
    def error(self, _event: str, **_campos: Any) -> None: ...      # noqa: E704

    @property
    def segundos(self) -> float:
        return 0.0


sin_log = _SinLog()


class BaseTopicModel(ABC):
    """Interfaz base abstracta para modelos de tópicos.

    Todos los modelos deben implementar los métodos de entrenamiento (`fit`),
    inferencia (`transform`) y extracción de tópicos (`get_topics`).
    """

    UNIDAD_POR_DEFECTO: str = "mensaje"

    @abstractmethod
    def fit(
        self,
        texts: Sequence[str],
        ids: Sequence[int] | None = None,
        **kwargs: Any,
    ) -> "BaseTopicModel":
        """Entrena el modelo sobre un conjunto de textos preprocesados.

        Args:
            texts: Secuencia de textos limpios (un string por documento).
            ids: Identificadores únicos de los mensajes (ej. `id_m` de la base de datos)
                 para mantener la correspondencia en caso de descarte o filtrado.
            **kwargs: Parámetros adicionales específicos del algoritmo.

        Returns:
            self: La instancia del modelo entrenada.
        """
        pass

    @abstractmethod
    def transform(
        self,
        texts: Sequence[str],
        ids: Sequence[int] | None = None,
        **kwargs: Any,
    ) -> Any:
        """Infiere la distribución o asignación de tópicos para un conjunto de textos.

        Args:
            texts: Secuencia de textos limpios a clasificar.
            ids: Identificadores únicos de los mensajes.
            **kwargs: Parámetros adicionales de inferencia.

        Returns:
            Estructura con la distribución documento-tópico o asignaciones.
        """
        pass

    def fit_transform(
        self,
        texts: Sequence[str],
        ids: Sequence[int] | None = None,
        **kwargs: Any,
    ) -> Any:
        """Ajusta el modelo e infiere las asignaciones de tópicos sobre el mismo corpus."""
        return self.fit(texts, ids=ids, **kwargs).transform(texts, ids=ids, **kwargs)

    @abstractmethod
    def get_topics(self, top_n: int = 10) -> list[dict[str, Any]]:
        """Extrae los tópicos generados y sus palabras clave más representativas.

        Args:
            top_n: Cantidad de palabras principales a devolver por cada tópico.

        Returns:
            Lista de diccionarios con la información de cada tópico
            (ej. índice local, nombre descriptivo, lista de (palabra, peso)).
        """
        pass

