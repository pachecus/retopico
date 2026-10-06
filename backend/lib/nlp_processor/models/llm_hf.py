"""
LLM de HuggingFace para `LLMTopicModel`
=======================================
Propósito:
----------
Aísla "cómo se le pide texto a un LLM" de la lógica de tópicos de `llm.py`.
Todo se reduce a una función `generate(prompt: str) -> str`, así el modelo de
tópicos no sabe cómo se carga ni dónde corre el LLM.

El LLM corre local con `transformers`: cualquier modelo de generación de texto
de HuggingFace Hub (Gemma, Qwen, Llama, Salamandra...). Se descarga la primera
vez; los modelos gated (Gemma, Llama) necesitan `HF_TOKEN`.

Las dependencias (`torch`, `transformers`) se importan adentro de las
funciones: importar `nlp_processor` no las exige, sólo usar este modelo.
"""

from __future__ import annotations

from functools import lru_cache
from typing import Callable


@lru_cache(maxsize=None)
def _load_local_model(model_id: str):
    """Carga tokenizer + modelo una sola vez por `model_id` y los deja en
    memoria: lo caro es la carga, no cada pedido.
    """
    import torch
    from transformers import AutoModelForCausalLM, AutoTokenizer

    try:
        tokenizer = AutoTokenizer.from_pretrained(model_id)
        # Sin GPU (el caso del proyecto) se carga en CPU y en float32: bfloat16
        # en CPU es mucho más lento o directamente no está soportado.
        model = AutoModelForCausalLM.from_pretrained(
            model_id,
            dtype=torch.bfloat16 if torch.cuda.is_available() else torch.float32,
            device_map="auto" if torch.cuda.is_available() else None,
        )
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


def build_generator(model_id: str, max_new_tokens: int, temperature: float) -> Callable[[str], str]:
    """Devuelve `generate(prompt) -> str` para el modelo pedido.

    No carga nada todavía: el modelo se carga en el primer pedido (y queda
    cacheado para los siguientes).
    """
    def generate(prompt: str) -> str:
        import torch

        tokenizer, model = _load_local_model(model_id)
        # `return_dict=True` explícito: según la versión de `transformers`,
        # `apply_chat_template` devuelve un tensor o un dict.
        inputs = tokenizer.apply_chat_template(
            [{"role": "user", "content": prompt}],
            add_generation_prompt=True,
            return_tensors="pt",
            return_dict=True,
        ).to(model.device)

        with torch.no_grad():
            output_ids = model.generate(
                **inputs,
                max_new_tokens=max_new_tokens,
                do_sample=temperature > 0,
                temperature=temperature if temperature > 0 else None,
                pad_token_id=tokenizer.eos_token_id,
            )

        # `output_ids` incluye el prompt; sólo interesan los tokens nuevos.
        generated = output_ids[0][inputs["input_ids"].shape[-1]:]
        return tokenizer.decode(generated, skip_special_tokens=True).strip()

    return generate
