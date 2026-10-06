"""
LLM de HuggingFace para `LLMTopicModel`
=======================================
Propósito:
----------
Aísla "cómo se le pide texto a un LLM" de la lógica de tópicos de `llm.py`.
`llm.py` sólo ve un objeto que se llama con la consigna y sus ejemplos
resueltos y devuelve el texto de la respuesta; no sabe cómo se carga el
modelo, qué formato de prompt usa ni dónde corre.

Los ejemplos (de 0 a N, texto libre) van en un bloque después de la consigna,
con el mismo texto en los dos formatos: sin ejemplos es zero-shot, con uno
one-shot, con más few-shot.

El LLM corre local con `transformers`: cualquier modelo de generación de texto
de HuggingFace Hub (Gemma, Qwen, Llama, Salamandra...). Se descarga la primera
vez; los modelos gated (Gemma, Llama) necesitan `HF_TOKEN`.

Formatos de prompt:
-------------------
- ``"chat"``: para modelos instruct (``-it``, ``-Instruct``). La consigna y
  los ejemplos van como mensaje del usuario dentro de la plantilla de chat del
  tokenizer.
- ``"completion"``: para modelos base, que sólo saben continuar texto. Va la
  consigna con los ejemplos y al final ``Respuesta:`` seguido de ``{``, así el
  modelo arranca escribiendo el JSON. La generación se corta cuando el objeto
  JSON se cierra. Un modelo base sigue mucho mejor un ejemplo que una
  consigna: sin ejemplos, hay que esperar muchas respuestas inválidas.
- ``"auto"``: ``"chat"`` si el tokenizer tiene plantilla de chat,
  ``"completion"`` si no. Ojo: algunos modelos base (ej. ``Qwen/Qwen2.5-1.5B``)
  traen plantilla de chat aunque no estén entrenados para usarla; con esos hay
  que forzar ``"completion"``.

Dónde y cómo se carga (dispositivo, precisión, `trust_remote_code`, hilos) es
configuración de ejecución (`ConfigCarga`, en `ejecucion.py`), no del modelo:
CPU y float32 salvo que se pida otra cosa.

Las dependencias (`torch`, `transformers`) se importan adentro de las
funciones: importar `nlp_processor` no las exige, sólo usar este modelo.
"""

from __future__ import annotations

import re
import time
from functools import lru_cache
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from ..ejecucion import ConfigCarga

PROMPT_FORMATS = ("auto", "chat", "completion")

# Bloque de razonamiento de los modelos que "piensan" antes de responder
# (Qwen3, DeepSeek-R1). Puede venir sin cerrar si se cortó por tokens.
_THINK_BLOCK = re.compile(r"<think>.*?(</think>|$)", re.DOTALL)


@lru_cache(maxsize=None)
def _load_local_model(model_id: str, device: str, dtype: str, trust_remote_code: bool):
    """Carga tokenizer + modelo una sola vez por combinación de argumentos y los
    deja en memoria: lo caro es la carga, no cada pedido.
    """
    import torch
    from transformers import AutoModelForCausalLM, AutoTokenizer

    try:
        tokenizer = AutoTokenizer.from_pretrained(model_id, trust_remote_code=trust_remote_code)
        model = AutoModelForCausalLM.from_pretrained(
            model_id,
            dtype=getattr(torch, dtype),
            trust_remote_code=trust_remote_code,
        ).to(device)
    except OSError as error:
        # `from_pretrained` levanta OSError tanto si el modelo no está
        # descargado (sin red) como si es gated y falta el token.
        raise OSError(
            f"No se pudo cargar '{model_id}'. Si es un modelo gated (Gemma, Llama), "
            "aceptá la licencia en su página de HuggingFace y definí HF_TOKEN; "
            "si corre sin internet, el modelo tiene que estar descargado antes. "
            f"Error original: {error}"
        ) from error
    model.eval()
    return tokenizer, model


def _context_window(model) -> int | None:
    """Largo máximo de contexto (prompt + respuesta) del modelo, si lo declara."""
    config = model.config
    # Los modelos multimodales guardan la config del texto aparte.
    if hasattr(config, "get_text_config"):
        config = config.get_text_config()
    return getattr(config, "max_position_embeddings", None)


def _pad_token_id(tokenizer) -> int | None:
    """El pad del tokenizer o, si no tiene, el primer token de fin. Algunos
    tokenizers (Llama 3) declaran varios tokens de fin.
    """
    if tokenizer.pad_token_id is not None:
        return tokenizer.pad_token_id
    eos = tokenizer.eos_token_id
    if isinstance(eos, (list, tuple)):
        return eos[0] if eos else None
    return eos


def _strip_thinking(text: str) -> str:
    return _THINK_BLOCK.sub("", text).strip()


def _json_closed(text: str, depth: int) -> bool:
    """Si el objeto JSON se cerró, partiendo de `depth` llaves abiertas. Las
    llaves dentro de strings no cuentan.
    """
    in_string = escaped = False
    for char in text:
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
        elif char == '"':
            in_string = True
        elif char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return True
    return False


def _with_examples(instruction: str, examples: list[tuple[str, str]]) -> str:
    """La consigna seguida del bloque de ejemplos, si hay."""
    if not examples:
        return instruction
    block = "\n\n".join(
        f"Ejemplo {n}\nEntrada:\n{entrada}\nRespuesta:\n{respuesta}"
        for n, (entrada, respuesta) in enumerate(examples, start=1)
    )
    return f"{instruction}\n\nEjemplos de entrada y respuesta, con otros datos:\n\n{block}"


def _completion_text(instruction: str, examples: list[tuple[str, str]]) -> str:
    final = "Respuesta para los datos de esta consigna:" if examples else "Respuesta:"
    return f"{_with_examples(instruction, examples)}\n\n{final}\n{{"


class HFGenerator:
    """Le pide texto a un modelo de HuggingFace con el formato que corresponda.

    No carga nada al construirse: el modelo se carga en el primer pedido (y
    queda cacheado para los siguientes, también entre instancias).

    Args:
        model_id: Id del modelo en HuggingFace Hub.
        max_new_tokens: Límite de la respuesta.
        temperature: 0 = generación determinista (greedy).
        prompt_format: ``"auto"``, ``"chat"`` o ``"completion"`` (ver el
            docstring del módulo).
        log: :class:`~lib.joblog.JobLog`, o cualquier objeto con ``info`` y
            ``warning``.
        carga: Dispositivo, precisión, ``trust_remote_code`` e hilos. ``None``
            usa los valores por defecto de `ConfigCarga`.
    """

    def __init__(
        self,
        model_id: str,
        max_new_tokens: int,
        temperature: float,
        prompt_format: str,
        log: Any,
        carga: ConfigCarga | None = None,
    ) -> None:
        if prompt_format not in PROMPT_FORMATS:
            raise ValueError(f"prompt_format debe ser uno de {PROMPT_FORMATS}, recibió {prompt_format!r}.")
        self.model_id = model_id
        self.max_new_tokens = max_new_tokens
        self.temperature = temperature
        self.requested_format = prompt_format
        self._log = log
        if carga is None:
            from ..ejecucion import ConfigCarga
            carga = ConfigCarga()
        self.carga = carga
        self._tokenizer = None
        self._model = None
        self.prompt_format: str | None = None  # el efectivo, resuelto al cargar
        self.context_window: int | None = None

    def load(self) -> None:
        """Carga el modelo y resuelve el formato. Llamarlo antes del primer
        pedido hace que los errores de configuración aparezcan al arrancar.

        Raises:
            OSError: Si el modelo no se puede bajar o cargar.
            ValueError: Si se pidió ``"chat"`` y el modelo no tiene plantilla,
                o ``"cuda"`` y torch no ve una GPU.
        """
        if self._model is not None:
            return
        import torch

        if self.carga.dispositivo == "cuda" and not torch.cuda.is_available():
            raise ValueError(
                "Se pidió dispositivo 'cuda' pero torch no ve ninguna GPU. Las "
                "instalaciones del proyecto (imagen de processing y cluster) traen "
                "torch sólo para CPU: usar 'cpu', o instalar torch con CUDA y correr "
                "en una máquina con GPU."
            )
        if self.carga.hilos is not None:
            torch.set_num_threads(self.carga.hilos)
        start = time.monotonic()
        tokenizer, model = _load_local_model(
            self.model_id, self.carga.dispositivo, self.carga.precision, self.carga.trust_remote_code,
        )
        has_template = bool(getattr(tokenizer, "chat_template", None))

        if self.requested_format == "chat" and not has_template:
            raise ValueError(
                f"'{self.model_id}' no tiene plantilla de chat, así que no es un "
                "modelo instruct: usá prompt_format 'completion' (o 'auto'), o la "
                "variante instruct del modelo (-it, -Instruct)."
            )
        if self.requested_format == "auto":
            self.prompt_format = "chat" if has_template else "completion"
        else:
            self.prompt_format = self.requested_format

        self._tokenizer, self._model = tokenizer, model
        self.context_window = _context_window(model)
        self._log.info(
            "llm_hf_loaded",
            model=self.model_id,
            prompt_format=self.prompt_format,
            requested_format=self.requested_format,
            context_window=self.context_window,
            dispositivo=self.carga.dispositivo,
            precision=self.carga.precision,
            trust_remote_code=self.carga.trust_remote_code,
            hilos=torch.get_num_threads(),
            secs=round(time.monotonic() - start, 1),
        )

    def _encode(self, instruction: str, examples: list[tuple[str, str]]):
        if self.prompt_format == "chat":
            # `return_dict=True` explícito: según la versión de `transformers`,
            # `apply_chat_template` devuelve un tensor o un dict.
            # `enable_thinking=False` apaga el razonamiento en los modelos que
            # lo soportan (Qwen3); las plantillas que no lo usan lo ignoran.
            return self._tokenizer.apply_chat_template(
                [{"role": "user", "content": _with_examples(instruction, examples)}],
                add_generation_prompt=True,
                enable_thinking=False,
                return_tensors="pt",
                return_dict=True,
            )
        return self._tokenizer(_completion_text(instruction, examples), return_tensors="pt")

    def _warn_if_too_long(self, prompt_tokens: int) -> None:
        if self.context_window and prompt_tokens + self.max_new_tokens > self.context_window:
            self._log.warning(
                "llm_prompt_too_long",
                detail="El prompt más la respuesta no entran en el contexto del modelo: "
                "bajar el tamaño del lote, max_chars_per_message o la cantidad de ejemplos.",
                prompt_tokens=prompt_tokens,
                max_new_tokens=self.max_new_tokens,
                context_window=self.context_window,
            )

    def __call__(self, instruction: str, examples: list[tuple[str, str]]) -> str:
        """Devuelve la respuesta del modelo, sin el bloque de razonamiento.

        Args:
            instruction: La consigna completa, con los datos.
            examples: ``(entrada, respuesta)`` de cada caso resuelto, de 0 a N.
        """
        import torch

        self.load()
        inputs = self._encode(instruction, examples).to(self._model.device)
        prompt_tokens = inputs["input_ids"].shape[-1]
        self._warn_if_too_long(prompt_tokens)

        stopping = None
        if self.prompt_format == "completion":
            from transformers import StoppingCriteria, StoppingCriteriaList

            tokenizer = self._tokenizer

            class _JsonClosed(StoppingCriteria):
                """Corta cuando se cierra la `{` que quedó abierta en el
                prompt: los modelos base si no siguen escribiendo otro ejemplo.
                """

                def __call__(self, input_ids, scores, **kwargs):
                    text = tokenizer.decode(input_ids[0, prompt_tokens:], skip_special_tokens=True)
                    done = _json_closed(text, depth=1)
                    return torch.full((input_ids.shape[0],), done, dtype=torch.bool, device=input_ids.device)

            stopping = StoppingCriteriaList([_JsonClosed()])

        with torch.no_grad():
            output_ids = self._model.generate(
                **inputs,
                max_new_tokens=self.max_new_tokens,
                do_sample=self.temperature > 0,
                temperature=self.temperature if self.temperature > 0 else None,
                pad_token_id=_pad_token_id(self._tokenizer),
                stopping_criteria=stopping,
            )

        # `output_ids` incluye el prompt; sólo interesan los tokens nuevos.
        generated = output_ids[0][prompt_tokens:]
        text = _strip_thinking(self._tokenizer.decode(generated, skip_special_tokens=True))
        # En "completion" la `{` inicial quedó en el prompt.
        return "{" + text if self.prompt_format == "completion" else text
