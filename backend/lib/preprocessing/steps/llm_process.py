"""Paso que le pasa el texto a un LLM chico, instruction-tuned, corriendo
localmente con `transformers` (`AutoModelForCausalLM` + `AutoTokenizer`), y
se queda con lo que el modelo devuelve.

A diferencia del resto de los pasos de este paquete (que son transformaciones
deterministas: sacar ruido, lematizar, expandir jergas), este paso delega la
transformación en un modelo de lenguaje según la instrucción que se le pase
en `prompt`. Sirve para normalizaciones que serían tediosas de escribir a
mano como reglas (parafrasear, corregir errores de tipeo más allá de lo que
corrige `normalize_orthography`, resumir, etc.), pero con dos costos que no
tienen los demás pasos: es mucho más lento (inferencia de un modelo de
lenguaje por mensaje, no una regex) y no es determinista (mismo texto de
entrada puede dar salidas levemente distintas entre corridas). Para un
backfill de millones de mensajes esto puede ser el cuello de botella del
pipeline entero; conviene medir el tiempo por mensaje antes de dejarlo en un
pipeline productivo, y considerar correrlo sólo sobre una muestra si el
volumen no da los tiempos.

`params_p` tiene que traer el modelo explícitamente, no hay default:

    {
        "modulo": "llm_process",
        "modelo": "Qwen/Qwen2.5-1.5B-Instruct",
        "prompt": "Corregí errores de tipeo y devolvé sólo el texto corregido, sin comentarios: {texto}"
    }

- `modelo`: id de HuggingFace Hub del modelo instruction-tuned a usar.
  Pensado para los dos que se evaluaron acá:
    - "Qwen/Qwen2.5-1.5B-Instruct"
    - "BSC-LT/salamandra-2b-instruct" (entrenado con más foco en español que
      Qwen, puede rendir mejor para jerga/ortografía rioplatense)
  pero acepta cualquier id de un modelo chat/instruct compatible con
  `tokenizer.apply_chat_template`.
- `prompt`: template de la instrucción, con `{texto}` como placeholder del
  mensaje a procesar. Sin default: la instrucción cambia demasiado según qué
  se quiera lograr (corregir, resumir, normalizar) como para adivinar una
  general.
- `max_new_tokens` (default 128): límite de longitud de la respuesta.
- `temperatura` (default 0.0, greedy): al no ser 0 el modelo deja de ser
  determinista corrida a corrida; se deja en 0 por default porque este es un
  pipeline de preprocesamiento de datos, no un chat, y conviene reproducible.

Descarga el modelo de HuggingFace Hub la primera vez que se usa (varios GB
según el modelo) y lo mantiene en memoria: `_get_model` cachea `(tokenizer,
modelo)` por nombre de modelo con `lru_cache`, para no recargarlo en cada
mensaje. Si el contenedor de `orchestrators/processing` no tiene salida a
internet la primera descarga falla (mismo tipo de problema que
`autocorrect`/`stanza`/`demoji` en los otros pasos), y si no tiene GPU la
inferencia en CPU va a ser considerablemente más lenta.
"""

from functools import lru_cache

from . import step


@lru_cache(maxsize=None)
def _get_model(model_id: str):
    """Carga tokenizer + modelo una sola vez por `model_id` y los deja en
    memoria. Lo caro acá es la carga del modelo (descarga + a memoria/GPU),
    no la inferencia de un mensaje puntual.
    """
    import torch
    from transformers import AutoModelForCausalLM, AutoTokenizer

    tokenizer = AutoTokenizer.from_pretrained(model_id)
    # Sin GPU (el caso del proyecto) se carga en CPU y en float32, porque
    # bfloat16 en CPU es mucho más lento o directamente no está soportado.
    # Con GPU, `device_map="auto"` necesita además `accelerate`, que no está
    # en requirements-llm.txt.
    model = AutoModelForCausalLM.from_pretrained(
        model_id,
        dtype=torch.bfloat16 if torch.cuda.is_available() else torch.float32,
        device_map="auto" if torch.cuda.is_available() else None,
    )
    model.eval()
    return tokenizer, model


def _generate(model_id: str, prompt: str, max_new_tokens: int, temperature: float) -> str:
    import torch

    tokenizer, model = _get_model(model_id)

    messages = [{"role": "user", "content": prompt}]
    # `return_dict=True` explícito: según la versión de `transformers`,
    # `apply_chat_template` devuelve un tensor pelado o un dict
    # (`input_ids` + `attention_mask`). Pidiendo siempre el dict, el código
    # de abajo funciona igual con cualquiera de las dos.
    inputs = tokenizer.apply_chat_template(
        messages, add_generation_prompt=True, return_tensors="pt", return_dict=True
    ).to(model.device)

    with torch.no_grad():
        output_ids = model.generate(
            **inputs,
            max_new_tokens=max_new_tokens,
            do_sample=temperature > 0,
            temperature=temperature if temperature > 0 else None,
            pad_token_id=tokenizer.eos_token_id,
        )

    # `output_ids` incluye el prompt de entrada; nos quedamos sólo con los
    # tokens generados después de él.
    generated = output_ids[0][inputs["input_ids"].shape[-1]:]
    return tokenizer.decode(generated, skip_special_tokens=True).strip()


@step("llm_process")
def execute(text: str, params: dict) -> str:
    model_id = params.get("modelo")
    if not model_id:
        raise ValueError(
            "llm_process necesita 'modelo' en params_p: el id de HuggingFace "
            "Hub del modelo instruction-tuned a usar (por ejemplo "
            "'Qwen/Qwen2.5-1.5B-Instruct' o 'BSC-LT/salamandra-2b-instruct')."
        )

    prompt_template = params.get("prompt")
    if not prompt_template:
        raise ValueError(
            "llm_process necesita 'prompt' en params_p: el template de la "
            "instrucción, con '{texto}' como placeholder del mensaje a "
            "procesar."
        )

    max_new_tokens = params.get("max_new_tokens", 128)
    temperature = params.get("temperatura", 0.0)

    prompt = prompt_template.format(texto=text)
    return _generate(model_id, prompt, max_new_tokens, temperature)
