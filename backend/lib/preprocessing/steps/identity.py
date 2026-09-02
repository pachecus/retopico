"""Paso identidad: no transforma el texto.

No limpia nada. Sirve para dos cosas:

1. Probar el mecanismo de encadenado (registro, dispatch, pipeline) sin
   depender todavía de ninguna librería pesada de NLP.
2. Ser la plantilla de cómo se escribe un paso nuevo: misma firma
   `(text: str, params: dict) -> str`, un `@step("key")` con la clave que
   después va a aparecer en `params_p['modulo']` del catálogo.

`params` se recibe pero no se usa: se acepta igual porque todo paso tiene que
aceptarlo, ya que el pipeline no sabe de antemano cuáles lo necesitan.
"""

from . import step


@step("identity")
def execute(text: str, params: dict) -> str:
    return text
