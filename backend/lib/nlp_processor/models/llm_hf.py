"""
LLM de HuggingFace para `LLMTopicModel`: recibe la consigna y sus ejemplos y
devuelve el texto de la respuesta. Sirve cualquier modelo de generación de texto
del Hub; los gated (Gemma, Llama) necesitan `HF_TOKEN`.

Formatos de prompt:
- ``"chat"``: modelos instruct. La consigna y los ejemplos van como mensaje del
  usuario en la plantilla de chat del tokenizer.
- ``"completion"``: modelos base, que sólo continúan texto. El prompt termina en
  ``Respuesta:`` y ``{``, y la generación se corta al cerrarse el JSON. Siguen
  mucho mejor un ejemplo que una consigna.
- ``"auto"``: ``"chat"`` si el tokenizer tiene plantilla de chat. Ojo: algunos
  modelos base (ej. ``Qwen/Qwen2.5-1.5B``) la traen sin estar entrenados para
  usarla; con esos hay que forzar ``"completion"``.

`torch` y `transformers` se importan adentro de las funciones: importar
`nlp_processor` no los exige.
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


@lru_cache(maxsize=1)
def _load_local_model(model_id: str, device: str, dtype: str, trust_remote_code: bool):
    """Carga tokenizer + modelo una sola vez y los deja en memoria: lo caro es la
    carga, no cada pedido. Solo el último: el orquestador no se reinicia entre
    corridas, y cada LLM distinto que quedara cargado ocuparía varios GB.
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


def _json_done(text: str, depth: int, at_close: bool) -> bool:
    """Si hay que cortar la generación, partiendo de `depth` llaves abiertas.

    Con `at_close` (formato "completion"), apenas se cierra el objeto. Sin él
    (formato "chat"), recién cuando después del JSON cerrado aparece texto que
    no es otro JSON: el modelo terminó y siguió de largo. No se corta al cerrar
    porque algunos modelos parten la respuesta en varios objetos seguidos. Las
    llaves dentro de strings no cuentan.
    """
    # Un bloque de razonamiento puede traer llaves que no son la respuesta.
    if "<think>" in text:
        if "</think>" not in text:
            return False
        text = text.rsplit("</think>", 1)[1]
    opened = depth > 0
    in_string = escaped = False
    for char in text:
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
        elif char == '"' and depth > 0:
            in_string = True
        elif char == "{":
            depth += 1
            opened = True
        elif char == "}":
            depth = max(depth - 1, 0)
            if at_close and depth == 0:
                return True
        elif opened and depth == 0 and not char.isspace() and char not in "`,]":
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

    No carga nada al construirse: el modelo se carga en el primer pedido y
    queda cacheado, también entre instancias. `carga` (un `ConfigCarga`) dice
    dónde y cómo; ``None`` usa sus valores por defecto.
    """

    def __init__(
        self,
        model_id: str,
        max_new_tokens: int | None,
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
            OSError: El modelo no se puede bajar o cargar.
            ValueError: Se pidió ``"chat"`` sin plantilla, o ``"cuda"`` sin GPU.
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
        if self.max_new_tokens is None and not self.context_window:
            raise ValueError(
                f"'{self.model_id}' no declara su largo de contexto, así que con max_new_tokens=None "
                "no se puede calcular el máximo de la respuesta: indicar un max_new_tokens."
            )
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
        if self.max_new_tokens is None:
            return  # el máximo se calcula con lo que queda del contexto
        if self.context_window and prompt_tokens + self.max_new_tokens > self.context_window:
            self._log.warning(
                "llm_prompt_too_long",
                detail="El prompt más la respuesta no entran en el contexto del modelo: "
                "bajar el tamaño del lote, max_chars_per_message o la cantidad de ejemplos.",
                prompt_tokens=prompt_tokens,
                max_new_tokens=self.max_new_tokens,
                context_window=self.context_window,
            )

    def __call__(
        self, instruction: str, examples: list[tuple[str, str]], max_new_tokens: int | None = None,
    ) -> str:
        """La respuesta del modelo, sin el bloque de razonamiento. `examples`
        son los ``(entrada, respuesta)`` de los casos resueltos, de 0 a N.
        `max_new_tokens` achica el límite de la respuesta para este pedido."""
        import torch
        from transformers import StoppingCriteria, StoppingCriteriaList

        self.load()
        inputs = self._encode(instruction, examples).to(self._model.device)
        prompt_tokens = inputs["input_ids"].shape[-1]
        self._warn_if_too_long(prompt_tokens)
        if self.max_new_tokens is None:
            # Sin tope propio: lo que queda del contexto después del prompt.
            disponibles = self.context_window - prompt_tokens
            if disponibles < 1:
                raise ValueError(
                    f"el prompt ({prompt_tokens} tokens) ocupa todo el contexto del modelo "
                    f"({self.context_window}): bajar el tamaño del lote, max_chars_per_message "
                    "o la cantidad de ejemplos."
                )
            max_tokens = min(max_new_tokens or disponibles, disponibles)
        else:
            max_tokens = min(max_new_tokens or self.max_new_tokens, self.max_new_tokens)

        tokenizer = self._tokenizer
        # En "completion" la `{` quedó abierta en el prompt y se corta al cerrarla:
        # los modelos base si no siguen escribiendo otro ejemplo.
        completion = self.prompt_format == "completion"

        class _JsonDone(StoppingCriteria):
            def __call__(self, input_ids, scores, **kwargs):
                text = tokenizer.decode(input_ids[0, prompt_tokens:], skip_special_tokens=True)
                done = _json_done(text, depth=int(completion), at_close=completion)
                return torch.full((input_ids.shape[0],), done, dtype=torch.bool, device=input_ids.device)

        with torch.no_grad():
            output_ids = self._model.generate(
                **inputs,
                max_new_tokens=max_tokens,
                do_sample=self.temperature > 0,
                temperature=self.temperature if self.temperature > 0 else None,
                pad_token_id=_pad_token_id(self._tokenizer),
                stopping_criteria=StoppingCriteriaList([_JsonDone()]),
            )

        # `output_ids` incluye el prompt; sólo interesan los tokens nuevos.
        generated = output_ids[0][prompt_tokens:]
        text = _strip_thinking(self._tokenizer.decode(generated, skip_special_tokens=True))
        # En "completion" la `{` inicial quedó en el prompt.
        return "{" + text if self.prompt_format == "completion" else text
