"""Paso que le pasa el texto a Gemma (la familia de modelos abiertos de
Google) corriendo localmente con `transformers`, según una instrucción libre.

Es el mismo mecanismo que `llm_process.py` (misma carga cacheada del modelo,
misma generación con `apply_chat_template`; se reusa `_generate` de ahí en
vez de copiarlo), con un paso propio por dos motivos:

- Gemma es un modelo **gated** en HuggingFace Hub: antes de poder
  descargarlo hay que aceptar la licencia de Google en la página del modelo,
  con la cuenta de HuggingFace, y el proceso tiene que tener un token de esa
  cuenta en la variable de entorno `HF_TOKEN` (ver `.env.example`).
  `huggingface_hub` la lee sola; si falta, la descarga falla con un 401/403
  que este paso traduce a un mensaje accionable.
- Deja en el catálogo una fila "Gemma" separada de "LLM genérico", con su
  modelo por default, para comparar corridas entre familias de modelos.

`params_p`:

    {
        "modulo": "gemma_local",
        "modelo": "google/gemma-3-1b-it",
        "prompt": "Corregí errores de tipeo y devolvé sólo el texto corregido: {texto}"
    }

- `modelo` (default "google/gemma-3-1b-it", la variante instruct más chica,
  sólo texto; necesita `transformers` >= 4.50). Cualquier otro Gemma
  instruct (`google/gemma-3-4b-it`, ...) también sirve.
- `prompt` (obligatorio), `max_new_tokens` (default 128) y `temperatura`
  (default 0.0): igual que en `llm_process.py`.

Mismas advertencias que `llm_process.py`: descarga el modelo la primera vez
(sin internet falla, hay que bajarlo antes), es mucho más lento que los
pasos deterministas y en CPU todavía más.
"""

from . import step
from .llm_process import _generate

_DEFAULT_MODEL = "google/gemma-3-1b-it"


@step("gemma_local")
def execute(text: str, params: dict) -> str:
    prompt_template = params.get("prompt")
    if not prompt_template:
        raise ValueError(
            "gemma_local necesita 'prompt' en params_p: el template de la "
            "instrucción, con '{texto}' como placeholder del mensaje a "
            "procesar."
        )

    model_id = params.get("modelo", _DEFAULT_MODEL)
    max_new_tokens = params.get("max_new_tokens", 128)
    temperature = params.get("temperatura", 0.0)

    prompt = prompt_template.format(texto=text)
    try:
        return _generate(model_id, prompt, max_new_tokens, temperature)
    except OSError as error:
        # `from_pretrained` levanta OSError tanto si no hay token como si la
        # cuenta no aceptó la licencia del modelo gated.
        raise OSError(
            f"gemma_local no pudo cargar '{model_id}'. Gemma es un modelo gated: "
            "aceptá la licencia en su página de HuggingFace y definí HF_TOKEN "
            f"con un token de esa cuenta. Error original: {error}"
        ) from error
