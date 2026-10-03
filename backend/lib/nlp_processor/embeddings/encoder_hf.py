"""
Encoder de embeddings con modelos de HuggingFace
================================================
Propósito:
----------
Calcula embeddings de oraciones con `sentence-transformers`, que también envuelve
un modelo común de HuggingFace agregándole un pooling. Cualquier modelo del Hub
sirve, en el idioma que sea: es un parámetro del run y no algo fijo.

`torch` y `sentence-transformers` se importan recién al crear el encoder, así que
importar `lib.nlp_processor` no obliga a tenerlos instalados (BTM no los necesita).

Solo CPU por defecto. En el cluster, `hilos` tiene que coincidir con los núcleos
pedidos a SLURM (`--cpus-per-task`): pedir menos hilos que núcleos desperdicia
recursos y pedir más los hace competir entre sí.
"""

from __future__ import annotations

from typing import Any, Sequence

import numpy as np


class SentenceTransformerEncoder:
    """Cumple el protocolo `Encoder` de `almacen.py`.

    Args:
        nombre_modelo: Nombre en el Hub de HuggingFace o ruta a un modelo local,
            por ejemplo `sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2`.
        normalizar: Si los vectores se normalizan a norma 1.
        max_seq_length: Largo máximo en tokens; lo que pase se trunca. `None` deja el
            del modelo.
        batch_size: Textos por lote dentro del modelo.
        dispositivo: `"cpu"` o `"cuda"`.
        hilos: Hilos de `torch`. `None` deja el valor por defecto.
    """

    def __init__(
        self,
        nombre_modelo: str,
        *,
        normalizar: bool = False,
        max_seq_length: int | None = None,
        batch_size: int = 64,
        dispositivo: str = "cpu",
        hilos: int | None = None,
    ) -> None:
        import torch
        from sentence_transformers import SentenceTransformer

        if hilos is not None:
            torch.set_num_threads(hilos)

        self._modelo = SentenceTransformer(nombre_modelo, device=dispositivo)
        if max_seq_length is not None:
            self._modelo.max_seq_length = max_seq_length

        self.nombre = nombre_modelo
        self.normalizar = normalizar
        self.batch_size = batch_size
        # Se mide en lugar de preguntarle al modelo: el nombre del método que la
        # informa cambió entre versiones de sentence-transformers.
        self.dim = int(self._modelo.encode(["prueba"], show_progress_bar=False).shape[1])

    def encode(self, textos: Sequence[str]) -> np.ndarray:
        return self._modelo.encode(
            list(textos),
            batch_size=self.batch_size,
            normalize_embeddings=self.normalizar,
            show_progress_bar=False,
            convert_to_numpy=True,
        )

    def describir(self) -> dict[str, Any]:
        import sentence_transformers
        import torch
        import transformers

        return {
            "proveedor": "sentence-transformers",
            "nombre": self.nombre,
            "dim": self.dim,
            "normalizar": self.normalizar,
            "max_seq_length": self._modelo.max_seq_length,
            "versiones": {
                "sentence_transformers": sentence_transformers.__version__,
                "transformers": transformers.__version__,
                "torch": torch.__version__,
            },
        }
