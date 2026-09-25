"""Paso que le pasa el texto a Gemini a través de la API de Google (SDK
`google-genai`), según una instrucción libre.

A diferencia de `llm_process.py` y `gemma_local.py`, acá no se carga ningún
modelo en la máquina: cada mensaje es un pedido HTTP a Google. Eso tiene
consecuencias que los demás pasos no tienen:

- **Los mensajes salen del proyecto.** Cada texto que pasa por este paso se
  envía a los servidores de Google. Antes de correrlo sobre datos reales,
  confirmar con el equipo que eso es aceptable para el corpus.
- **Necesita una API key** en la variable de entorno `GEMINI_API_KEY` (ver
  `.env.example`). Se lee del entorno, nunca de `params_p`: el catálogo se
  ve desde el frontend y se exporta a YAML, y una key ahí quedaría expuesta.
- **Cuesta plata y tiene límites de uso** (pedidos por minuto y por día,
  según el plan). El cliente reintenta solo los errores transitorios (429 y
  5xx) con espera exponencial; si igual se agota, el mensaje falla y el
  orquestador lo registra como fallido sin cortar la corrida.
- **Necesita salida a internet**: en un nodo de cómputo del cluster sin red
  no funciona.

`params_p`:

    {
        "modulo": "gemini_api",
        "modelo": "gemini-2.5-flash-lite",
        "prompt": "Corregí errores de tipeo y devolvé sólo el texto corregido: {texto}"
    }

- `modelo` (obligatorio): id del modelo de Gemini. Sin default porque Google
  da de baja ids viejos con frecuencia; revisar la lista vigente en la
  documentación de la API antes de cargar la fila.
- `prompt` (obligatorio): template con `{texto}`, igual que `llm_process`.
- `max_output_tokens` (default 256) y `temperatura` (default 0.0).
- `sin_razonamiento` (default true): pide `thinking_budget=0`. Los modelos
  con "thinking" gastan parte de `max_output_tokens` en razonar antes de
  responder y, con un límite chico, pueden devolver la respuesta vacía; para
  normalizar texto no hace falta. Algunos modelos no permiten desactivarlo:
  si la API rechaza el pedido por eso, poner `false`.
- `reintentos` (default 5): intentos por mensaje ante errores transitorios.
"""

import os
from functools import lru_cache

from . import step


@lru_cache(maxsize=None)
def _get_client(attempts: int):
    """Un cliente por proceso (y por cantidad de reintentos): reusa la
    conexión HTTP entre mensajes en vez de abrir una nueva por cada uno.
    """
    from google import genai
    from google.genai import types

    api_key = os.environ.get("GEMINI_API_KEY")
    if not api_key:
        raise RuntimeError(
            "gemini_api necesita la variable de entorno GEMINI_API_KEY con una "
            "API key de Google AI Studio (ver .env.example)."
        )

    return genai.Client(
        api_key=api_key,
        http_options=types.HttpOptions(
            retry_options=types.HttpRetryOptions(attempts=attempts),
        ),
    )


@step("gemini_api")
def execute(text: str, params: dict) -> str:
    from google.genai import types

    model_id = params.get("modelo")
    if not model_id:
        raise ValueError(
            "gemini_api necesita 'modelo' en params_p: el id del modelo de "
            "Gemini a usar (por ejemplo 'gemini-2.5-flash-lite'; revisar la "
            "lista vigente en la documentación de la API)."
        )

    prompt_template = params.get("prompt")
    if not prompt_template:
        raise ValueError(
            "gemini_api necesita 'prompt' en params_p: el template de la "
            "instrucción, con '{texto}' como placeholder del mensaje a "
            "procesar."
        )

    config = types.GenerateContentConfig(
        temperature=params.get("temperatura", 0.0),
        max_output_tokens=params.get("max_output_tokens", 256),
    )
    if params.get("sin_razonamiento", True):
        config.thinking_config = types.ThinkingConfig(thinking_budget=0)

    client = _get_client(params.get("reintentos", 5))
    response = client.models.generate_content(
        model=model_id,
        contents=prompt_template.format(texto=text),
        config=config,
    )

    # `response.text` es None si el modelo no devolvió texto (bloqueo por
    # filtros de seguridad, o se quedó sin tokens razonando). Devolver ""
    # dejaría el mensaje "procesado" en silencio; mejor que falle y quede
    # registrado como fallido.
    if response.text is None:
        finish_reason = None
        if response.candidates:
            finish_reason = response.candidates[0].finish_reason
        raise ValueError(
            f"gemini_api: el modelo '{model_id}' no devolvió texto "
            f"(finish_reason={finish_reason})."
        )
    return response.text.strip()
