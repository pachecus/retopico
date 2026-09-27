"""
Proveedores de LLM para `LLMTopicModel`
=======================================
Propósito:
----------
Aísla "cómo se le pide texto a un LLM" de la lógica de tópicos de `llm.py`.
Cada proveedor se reduce a una función `generate(prompt: str) -> str`, así
el modelo no sabe si del otro lado hay un modelo local o una API.

Proveedores:
------------
- ``"transformers"``: modelo instruction-tuned corriendo local con
  `transformers` (Gemma, Qwen, Salamandra o cualquier modelo chat/instruct
  compatible con `apply_chat_template`). Descarga el modelo de HuggingFace
  Hub la primera vez; los modelos gated (Gemma) necesitan `HF_TOKEN`.
- ``"gemini"``: Gemini a través de la API de Google (`google-genai`).
  **Manda los mensajes a Google**, tiene costo y límites de uso, y necesita
  `GEMINI_API_KEY` y salida a internet.

Las dependencias (`torch`, `transformers`, `google-genai`) se importan adentro
de las funciones: importar `nlp_processor` no las exige, sólo usar este
modelo con el proveedor correspondiente.
"""

from __future__ import annotations

import os
from functools import lru_cache
from typing import Callable

PROVIDERS = ("transformers", "gemini")


# ----------------------------------------------------------------------
# transformers (local)
# ----------------------------------------------------------------------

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
            f"No se pudo cargar '{model_id}'. Si es un modelo gated (Gemma), "
            "aceptá la licencia en su página de HuggingFace y definí HF_TOKEN; "
            "si corre sin internet, el modelo tiene que estar descargado antes. "
            f"Error original: {error}"
        ) from error
    model.eval()
    return tokenizer, model


def _local_generator(model_id: str, max_new_tokens: int, temperature: float) -> Callable[[str], str]:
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


# ----------------------------------------------------------------------
# Gemini (API)
# ----------------------------------------------------------------------

@lru_cache(maxsize=None)
def _gemini_client(retries: int):
    """Un cliente por proceso: reusa la conexión HTTP entre pedidos. Reintenta
    solo los errores transitorios (429 y 5xx) con espera exponencial.
    """
    from google import genai
    from google.genai import types

    api_key = os.environ.get("GEMINI_API_KEY")
    if not api_key:
        raise RuntimeError(
            "El proveedor 'gemini' necesita la variable de entorno GEMINI_API_KEY "
            "con una API key de Google AI Studio (ver .env.example)."
        )
    return genai.Client(
        api_key=api_key,
        http_options=types.HttpOptions(
            retry_options=types.HttpRetryOptions(attempts=retries),
        ),
    )


def _gemini_generator(
    model_id: str,
    max_new_tokens: int,
    temperature: float,
    disable_thinking: bool,
    retries: int,
) -> Callable[[str], str]:
    def generate(prompt: str) -> str:
        from google.genai import types

        config = types.GenerateContentConfig(
            temperature=temperature,
            max_output_tokens=max_new_tokens,
            # Todas las respuestas que pide el modelo de tópicos son JSON:
            # con esto la API no las envuelve en ```json ... ```.
            response_mime_type="application/json",
        )
        if disable_thinking:
            # Los modelos con "thinking" gastan tokens de salida razonando y,
            # con un límite chico, pueden devolver la respuesta vacía.
            config.thinking_config = types.ThinkingConfig(thinking_budget=0)

        response = _gemini_client(retries).models.generate_content(
            model=model_id, contents=prompt, config=config,
        )
        # `response.text` es None si no devolvió texto (filtros de seguridad o
        # se quedó sin tokens). Devolver "" escondería el problema.
        if response.text is None:
            finish_reason = response.candidates[0].finish_reason if response.candidates else None
            raise ValueError(
                f"Gemini ('{model_id}') no devolvió texto (finish_reason={finish_reason})."
            )
        return response.text.strip()

    return generate


# ----------------------------------------------------------------------
# Punto de entrada
# ----------------------------------------------------------------------

def build_generator(
    provider: str,
    model_id: str,
    max_new_tokens: int,
    temperature: float,
    disable_thinking: bool = True,
    retries: int = 5,
) -> Callable[[str], str]:
    """Devuelve `generate(prompt) -> str` para el proveedor pedido.

    No carga nada todavía: el modelo local o el cliente de la API se crean en
    el primer pedido (y quedan cacheados para los siguientes).

    Raises:
        ValueError: Si el proveedor no existe.
    """
    if provider == "transformers":
        return _local_generator(model_id, max_new_tokens, temperature)
    if provider == "gemini":
        return _gemini_generator(model_id, max_new_tokens, temperature, disable_thinking, retries)
    raise ValueError(f"Proveedor de LLM desconocido: {provider!r}. Opciones: {', '.join(PROVIDERS)}.")
