"""
Encoder de embeddings con modelos de HuggingFace
================================================
Propósito:
----------
Calcula embeddings de oraciones con `sentence-transformers`, que también envuelve
un modelo común de HuggingFace agregándole un pooling. Cualquier modelo del Hub
sirve, en el idioma que sea: es un parámetro del run y no algo fijo.

El modelo se carga recién al calcular o al pedir `dim`: reutilizar embeddings ya
guardados no paga esa carga, que con el caché frío son minutos. Por eso `torch` y
`sentence-transformers` se importan recién ahí (BTM no los necesita).

Solo CPU por defecto. En el cluster, `hilos` tiene que coincidir con los núcleos
pedidos a SLURM (`--cpus-per-task`): pedir menos hilos que núcleos desperdicia
recursos y pedir más los hace competir entre sí.

Sin `max_seq_length`, el largo es el del modelo pero nunca más de `TOPE_TOKENS`.
Los modelos nuevos admiten textos muy largos (bge-m3 8.192 tokens, Qwen3-Embedding
32.768), y el encoder procesa de a lotes estirados al texto más largo del lote: con
un mensaje largo en el lote, la memoria de la atención se dispara y el proceso se
queda sin memoria (medido en octubre de 2026 con mensajes reales, en 4,5 GB). Los
mensajes de redes casi nunca pasan los 512 tokens: después del pipeline de
embeddings, el 0,05 % del corpus (ver el README de `nlp_processor`).

Con un texto que pasa del largo hay dos opciones (`largos`):

- `"cortar"` (el default): el modelo lee el principio y el resto no cuenta.
- `"promediar"`: el texto se parte en tramos que entran en el largo, cada tramo se
  embebe por separado y el vector del texto es el promedio de los de sus tramos,
  pesado por cuántos tokens tiene cada uno. Sigue siendo un vector por texto. Los
  textos que entran en el largo dan exactamente lo mismo que con `"cortar"`. La
  documentación de BERTopic no lo menciona: para documentos largos recomienda
  partirlos en documentos aparte, que acá rompería "un mensaje, un tópico".
"""

from __future__ import annotations

from typing import Any, Sequence

import numpy as np

# Tokens máximos por texto cuando no se pide otro largo. Los modelos que cortan
# antes (MiniLM y mpnet, en 128) quedan como están.
TOPE_TOKENS = 512

LARGOS = ("cortar", "promediar")


class SentenceTransformerEncoder:
    """Cumple el protocolo `Encoder` de `almacen.py`.

    Args:
        nombre_modelo: Nombre en el Hub de HuggingFace o ruta a un modelo local,
            por ejemplo `sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2`.
        normalizar: Si los vectores se normalizan a norma 1.
        max_seq_length: Largo máximo en tokens; lo que pase se trunca. `None` deja el
            del modelo, con `TOPE_TOKENS` como máximo.
        batch_size: Textos por lote dentro del modelo.
        dispositivo: `"cpu"` o `"cuda"`.
        hilos: Hilos de `torch`. `None` deja el valor por defecto.
        largos: `"cortar"` o `"promediar"`, qué hacer con un texto que pasa del
            largo (ver arriba).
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
        largos: str = "cortar",
    ) -> None:
        if largos not in LARGOS:
            raise ValueError(f"'largos' tiene que ser uno de {LARGOS}, no {largos!r}.")
        self.nombre = nombre_modelo
        self.normalizar = normalizar
        self.largos = largos
        self.batch_size = batch_size
        self._max_seq_length = max_seq_length
        self._dispositivo = dispositivo
        self._hilos = hilos
        self._cargado = None
        self._dim: int | None = None

    def _modelo(self):
        if self._cargado is None:
            import torch
            from sentence_transformers import SentenceTransformer

            if self._hilos is not None:
                torch.set_num_threads(self._hilos)
            modelo = SentenceTransformer(self.nombre, device=self._dispositivo)
            if self._max_seq_length is not None:
                modelo.max_seq_length = self._max_seq_length
            elif modelo.max_seq_length is None or modelo.max_seq_length > TOPE_TOKENS:
                modelo.max_seq_length = TOPE_TOKENS
            # Se mide en lugar de preguntarle al modelo: el nombre del método que la
            # informa cambió entre versiones de sentence-transformers.
            self._dim = int(modelo.encode(["prueba"], show_progress_bar=False).shape[1])
            self._cargado = modelo
        return self._cargado

    @property
    def dim(self) -> int:
        self._modelo()
        return self._dim

    def identidad_sin_cargar(self) -> dict[str, Any]:
        """La identidad del cálculo sin cargar el modelo: el mismo modelo da siempre
        la misma `dim` y el mismo `max_seq_length` por defecto (con el tope)."""
        identidad: dict[str, Any] = {
            "nombre": self.nombre, "normalizar": self.normalizar, "largos": self._largos_identidad(),
        }
        if self._max_seq_length is not None:
            identidad["max_seq_length"] = self._max_seq_length
        return identidad

    def _largos_identidad(self) -> str | None:
        # Solo "promediar" se anota: un cálculo de antes de esta opción, que no
        # dice nada, es el mismo que uno con "cortar".
        return None if self.largos == "cortar" else self.largos

    def encode(self, textos: Sequence[str]) -> np.ndarray:
        modelo = self._modelo()
        if self.largos == "promediar":
            return self._encode_promediando(modelo, list(textos))
        return modelo.encode(
            list(textos),
            batch_size=self.batch_size,
            normalize_embeddings=self.normalizar,
            show_progress_bar=False,
            convert_to_numpy=True,
        )

    def _encode_promediando(self, modelo, textos: list[str]) -> np.ndarray:
        """Cada texto que pasa del largo, partido en tramos que entran; su vector es
        el promedio de los de sus tramos, pesado por los tokens de cada tramo."""
        tokenizer = modelo.tokenizer
        # El largo cuenta los tokens especiales que agrega el modelo (inicio y fin).
        por_tramo = modelo.max_seq_length - tokenizer.num_special_tokens_to_add(pair=False)
        # verbose=False: solo se cuentan tokens, no se pasan al modelo, y el aviso
        # de "sequence length is longer" confundiría en el log.
        ids = tokenizer(textos, add_special_tokens=False, verbose=False)["input_ids"]

        tramos: list[str] = []
        de_texto: list[int] = []
        pesos: list[int] = []
        for i, (texto, tokens) in enumerate(zip(textos, ids)):
            if len(tokens) <= por_tramo:
                # Entra entero: el texto tal cual, para dar lo mismo que "cortar".
                tramos.append(texto)
                de_texto.append(i)
                pesos.append(1)
                continue
            for inicio in range(0, len(tokens), por_tramo):
                parte = tokens[inicio:inicio + por_tramo]
                # Al volver a tokenizar el texto de un tramo puede salir algún token
                # de más, que el modelo corta: se pierde como mucho el borde.
                tramos.append(tokenizer.decode(parte))
                de_texto.append(i)
                pesos.append(len(parte))

        vectores = modelo.encode(
            tramos, batch_size=self.batch_size, normalize_embeddings=False,
            show_progress_bar=False, convert_to_numpy=True,
        )
        de_texto_arr = np.asarray(de_texto)
        pesos_arr = np.asarray(pesos, dtype=np.float32)[:, None]
        salida = np.zeros((len(textos), vectores.shape[1]), dtype=np.float32)
        np.add.at(salida, de_texto_arr, vectores * pesos_arr)
        salida /= np.bincount(de_texto_arr, weights=pesos_arr[:, 0], minlength=len(textos))[:, None]
        if self.normalizar:
            salida /= np.linalg.norm(salida, axis=1, keepdims=True)
        return salida

    def describir(self) -> dict[str, Any]:
        import sentence_transformers
        import torch
        import transformers

        return {
            "proveedor": "sentence-transformers",
            "nombre": self.nombre,
            "dim": self.dim,
            "normalizar": self.normalizar,
            "max_seq_length": self._modelo().max_seq_length,
            "largos": self._largos_identidad(),
            "versiones": {
                "sentence_transformers": sentence_transformers.__version__,
                "transformers": transformers.__version__,
                "torch": torch.__version__,
            },
        }
