"""
LLM de Google Gemini para `LLMTopicModel` (`proveedor: gemini`): recibe la
consigna y sus ejemplos y devuelve el texto de la respuesta, como `HFGenerator`
en `llm_hf.py`. Así las estrategias y los prompts del catálogo sirven igual con
un modelo local que con Gemini.

Habla con la API de Google (`google-genai`): manda el texto de los mensajes a
Google, necesita al menos una key (`GEMINI_API_KEY` y/o `GEMINI_API_KEYS`, ver
`leer_claves`) y red en cada pedido, y tiene cuotas. Además de pedir:

- Fuerza la respuesta en JSON (`response_mime_type`) y apaga los filtros de
  seguridad: en comentarios de redes bloquean mensajes que no tienen nada de malo.
- Apaga el razonamiento (`thinking_budget=0`) en los modelos que piensan antes de
  responder (ej. `gemini-flash-latest`): esos tokens cuentan contra el límite de
  la respuesta, y una asignación (unos 12 tokens por mensaje) se quedaría vacía.
  Los que no razonan (ej. `gemini-flash-lite-latest`) rechazan la opción con un
  400: ahí se sigue sin ella.
- Al cargar valida cada key con una consulta de metadatos del modelo: las que la API
  rechaza se avisan en el log por su posición (ej. "2/4"), nunca por su valor, y no se
  usan en el run; el log informa cuántas quedaron válidas. Solo corta si ninguna lo es.
- Reintenta con backoff exponencial los errores transitorios (saturación 5xx,
  cuota por minuto 429, red) y las respuestas vacías. Los demás errores 4xx (modelo
  inexistente, pedido mal formado) cortan enseguida: reintentarlos no los arregla.
- Si se agota la cuota diaria de una key, pasa enseguida a la siguiente y sigue
  con ella hasta que se agote también. Con todas agotadas, espera y vuelve a
  probarlas cada hora, con un aviso en el log cada 15 minutos, en vez de cortar
  el run. Si después de `MAX_ESPERA_CUOTA_DIARIA` siguen agotadas (un modelo con
  cuota 0), corta. La cuota es por proyecto de Google Cloud, no por key: dos
  keys del mismo proyecto la comparten y no suman nada.
- Si durante el run la API rechaza una key (401, 403, "API key not valid", ej. un
  proyecto cancelado), se confirma con un segundo intento (`ESPERA_CONFIRMAR_CLAVE`)
  y se la descarta: no vuelve a usarse en el run y se sigue con las demás. Solo corta
  si todas quedan inválidas, igual que al arrancar (ver `_validar_claves`).
- Deja una pausa entre pedidos (`pausa_segundos`) para no pasar la cuota por minuto.

Una respuesta bloqueada por contenido (no cambia al repetirla) o vacía después de
los reintentos levanta `RespuestaVaciaGemini`, que es un `ValueError`: el modelo la trata como una
respuesta inválida (el lote se reintenta y lo que siga sin respuesta va a
"Otros"). Un error que no es de la respuesta (red, clave, modelo inexistente)
corta el run.

`google-genai` se importa adentro de las funciones: importar `nlp_processor` no
lo exige.
"""

from __future__ import annotations

import os
import time
from typing import Any

from .llm_hf import _with_examples

# Pausa entre pedidos por defecto: la del nivel gratuito de la API, que limita
# los pedidos por minuto.
PAUSA_POR_DEFECTO = 3.5
REINTENTOS = 5
# Con la cuota diaria agotada en todas las keys, cada cuánto se vuelve a probar
# y cada cuánto se avisa en el log que la corrida sigue viva.
SONDEO_CUOTA_DIARIA = 3600.0
LATIDO_CUOTA_DIARIA = 900.0
# Cuánto se espera, como mucho, a que vuelva la cuota diaria antes de cortar.
MAX_ESPERA_CUOTA_DIARIA = 48 * 3600.0
# Un rechazo de autenticación durante el run se confirma tras esta espera antes de
# descartar la key.
ESPERA_CONFIRMAR_CLAVE = 30.0

# Motivos de una respuesta sin texto que dependen del contenido: repetir el
# pedido da lo mismo.
_MOTIVOS_DE_BLOQUEO = ("SAFETY", "PROHIBITED_CONTENT", "BLOCKLIST", "SPII", "RECITATION")

_CATEGORIAS_DE_SEGURIDAD = (
    "HARM_CATEGORY_HARASSMENT",
    "HARM_CATEGORY_HATE_SPEECH",
    "HARM_CATEGORY_SEXUALLY_EXPLICIT",
    "HARM_CATEGORY_DANGEROUS_CONTENT",
    "HARM_CATEGORY_CIVIC_INTEGRITY",
)


class RespuestaVaciaGemini(ValueError):
    """Gemini no devolvió texto: lo bloquearon los filtros o se cortó por tokens."""


class RespuestaBloqueadaGemini(RespuestaVaciaGemini):
    """Sin texto por el contenido del pedido: repetirlo da lo mismo."""


def leer_claves() -> list[str]:
    """Las keys de Gemini: `GEMINI_API_KEY` primero y después las de
    `GEMINI_API_KEYS`, separadas por comas. Sin vacías ni repetidas, en orden.
    Conviene una por proyecto de Google Cloud: la cuota es del proyecto."""
    crudas = [os.environ.get("GEMINI_API_KEY") or ""]
    crudas += (os.environ.get("GEMINI_API_KEYS") or "").split(",")
    claves: list[str] = []
    for clave in (c.strip() for c in crudas):
        if clave and clave not in claves:
            claves.append(clave)
    return claves


def _codigo(error: Exception) -> int | None:
    """El código HTTP de un error de la API (`google.genai.errors.APIError.code`)."""
    codigo = getattr(error, "code", None)
    return codigo if isinstance(codigo, int) else None


def _es_permanente(error: Exception) -> bool:
    """Un 4xx que no es de cuota (429): clave inválida, modelo inexistente, pedido
    mal formado. No se arregla reintentando."""
    codigo = _codigo(error)
    return codigo is not None and 400 <= codigo < 500 and codigo != 429


def _es_clave_invalida(error: Exception) -> bool:
    """Si el error es de la key y no del pedido: 401, 403, o el 400 de "API key not
    valid". Con otra key el mismo pedido puede andar; un modelo inexistente (404) o un
    pedido mal formado fallarían igual con cualquiera."""
    codigo = _codigo(error)
    if codigo in (401, 403):
        return True
    texto = str(error).lower()
    return codigo == 400 and ("api key not valid" in texto or "api_key_invalid" in texto)


def _es_cuota_diaria(error: Exception) -> bool:
    """Si `error` es el 429 de la cuota diaria (y no el de la cuota por minuto)."""
    objetos = [error] + ([error.__cause__] if error.__cause__ is not None else [])
    for obj in objetos:
        texto = str(obj).lower()
        es_429 = "429" in texto or "resource_exhausted" in texto or getattr(obj, "code", None) == 429
        es_diaria = any(marca in texto for marca in ("per day", "perday", "per_day", "daily"))
        if es_429 and es_diaria:
            return True
        detalles = getattr(obj, "details", None)
        if isinstance(detalles, (list, tuple)):
            for detalle in detalles:
                d = str(detalle).lower()
                if ("perday" in d or "daily" in d) and ("429" in d or "exhausted" in d or "quota" in d):
                    return True
    return False


class GeminiGenerator:
    """Le pide texto a un modelo de Gemini. Misma interfaz que `HFGenerator`:
    `load()` y llamarlo con la consigna y los ejemplos.

    No se conecta al construirse: el cliente se crea en `load()`, que también
    revisa la librería y las keys, así los errores de configuración aparecen al
    arrancar y no en el primer lote.

    Con varias keys usa una hasta que se le agota la cuota diaria y recién ahí
    pasa a la siguiente (cada una con su cliente, creado al usarla por primera
    vez). Los logs nombran la key por su posición, nunca por su valor.
    """

    def __init__(
        self,
        model_id: str,
        max_new_tokens: int | None,
        temperature: float,
        log: Any,
        pausa_segundos: float | None = None,
        seed: int | None = None,
    ) -> None:
        self.model_id = model_id
        self.seed = seed
        # Se pide sin razonamiento hasta que el modelo diga que no lo acepta.
        self._sin_razonamiento = True
        self.max_new_tokens = max_new_tokens
        self.temperature = temperature
        self.pausa_segundos = PAUSA_POR_DEFECTO if pausa_segundos is None else max(0.0, float(pausa_segundos))
        self._log = log
        self._genai = None
        self._types = None
        self._claves: list[str] = []
        self._clientes: dict[int, Any] = {}
        # La key en uso, las que agotaron la cuota diaria (vuelven a probarse) y las
        # que la API rechazó durante el run (no vuelven), por posición.
        self._actual = 0
        self._agotadas: set[int] = set()
        self._invalidas: set[int] = set()
        # La key que acaba de dar un error de autenticación, a confirmar antes de descartarla.
        self._auth_dudosa: int | None = None
        self._ultimo_pedido: float | None = None

    def load(self) -> None:
        """Lee las keys y valida cada una (ver `_validar_claves`).

        Raises:
            ImportError: Falta `google-genai`.
            RuntimeError: No hay ninguna key (`GEMINI_API_KEY` ni `GEMINI_API_KEYS`),
                o la API las rechaza a todas.
        """
        if self._types is not None:
            return
        try:
            from google import genai
            from google.genai import types
        except ImportError as error:
            raise ImportError(
                "El proveedor 'gemini' necesita google-genai (lib/nlp_processor/"
                "requirements-llm.txt), que no está instalado en este entorno."
            ) from error
        claves = leer_claves()
        if not claves:
            raise RuntimeError(
                "El proveedor 'gemini' necesita una key de Google AI Studio en la variable "
                "de entorno GEMINI_API_KEY, o varias, separadas por comas, en GEMINI_API_KEYS "
                "(en el .env de la raíz del repo)."
            )
        self._genai = genai
        self._claves = claves
        validas, invalidas, sin_validar = self._validar_claves()
        self._types = types
        self._log.info(
            "llm_gemini_listo", model=self.model_id, claves_validas=validas,
            claves_invalidas=invalidas, sin_validar=sin_validar, pausa_segundos=self.pausa_segundos,
        )

    def _validar_claves(self) -> tuple[int, int, int]:
        """Prueba cada key con una consulta de metadatos del modelo (no es un pedido de
        generación) y avisa al arrancar de las que la API rechaza, nombradas por su
        posición: mejor saberlo ahora que a mitad de un run largo. Las rechazadas se
        reconfirman una vez tras `ESPERA_CONFIRMAR_CLAVE` y, si siguen igual, quedan
        descartadas (`_invalidas`) para todo el run. No corta mientras quede una sin
        rechazar. Un error de red, 5xx o 429 no prueba que la key esté mal: se avisa y
        la key se usa igual ("sin validar").

        Returns:
            Cantidad de keys válidas, inválidas y sin validar.

        Raises:
            RuntimeError: Todas las keys inválidas, o un error que no es de la key (el
                modelo no existe, consulta mal formada): fallaría igual con cualquiera.
        """
        rechazadas, omitidas = self._probar(range(len(self._claves)))
        if rechazadas:
            self._log.warning(
                "llm_gemini_clave_dudosa", detail="La API rechazó keys al validar: se confirma antes "
                "de descartarlas.", claves=", ".join(self._posicion(i) for i in rechazadas),
                espera_segundos=ESPERA_CONFIRMAR_CLAVE,
            )
            time.sleep(ESPERA_CONFIRMAR_CLAVE)
            rechazadas, omitidas_2 = self._probar(list(rechazadas))
            omitidas += omitidas_2
        self._invalidas = set(rechazadas)
        for indice, detalle in sorted(rechazadas.items()):
            self._log.warning(
                "llm_gemini_clave_invalida", detail="La API rechazó una key: no se va a usar en este "
                "run. Corregirla o sacarla del .env (GEMINI_API_KEY / GEMINI_API_KEYS).",
                clave=self._posicion(indice), error=detalle,
            )
        if len(self._invalidas) == len(self._claves):
            raise RuntimeError(
                f"Ninguna key de Gemini es válida para '{self.model_id}' "
                f"({', '.join(self._posicion(i) for i in sorted(self._invalidas))}): corregirlas o "
                "sacarlas del .env (GEMINI_API_KEY / GEMINI_API_KEYS)."
            )
        self._actual = next(i for i in range(len(self._claves)) if i not in self._invalidas)
        invalidas, sin_validar = len(self._invalidas), len(omitidas)
        return len(self._claves) - invalidas - sin_validar, invalidas, sin_validar

    def _probar(self, indices) -> tuple[dict[int, str], list[int]]:
        """Consulta el modelo con cada key de `indices`. Devuelve las rechazadas por la
        API por la key (posición -> detalle) y las que no se pudieron probar."""
        rechazadas: dict[int, str] = {}
        omitidas: list[int] = []
        for indice in indices:
            self._actual = indice
            try:
                self._cliente().models.get(model=self.model_id)
            except Exception as error:
                detalle = self._sin_claves(error)[:300]
                if _codigo(error) == 404:
                    raise RuntimeError(
                        f"El modelo '{self.model_id}' no existe para Gemini (404), probado con la key "
                        f"{self._posicion(indice)}: revisar el id del modelo. Respuesta de la API: {detalle}"
                    ) from None
                if _es_clave_invalida(error):
                    rechazadas[indice] = detalle
                elif _es_permanente(error):
                    raise RuntimeError(
                        f"Gemini rechazó la consulta de validación de '{self.model_id}' "
                        f"({_codigo(error)}) con la key {self._posicion(indice)}: {detalle}"
                    ) from None
                else:
                    omitidas.append(indice)
                    self._log.warning(
                        "llm_gemini_validacion_omitida", detail="No se pudo validar una key (error "
                        "transitorio): se usa igual y el pedido real la reintenta.",
                        clave=self._posicion(indice), error=detalle,
                    )
        return rechazadas, omitidas

    def _cliente(self):
        """El cliente de la key en uso; se crea la primera vez que se la usa."""
        if self._actual not in self._clientes:
            self._clientes[self._actual] = self._genai.Client(api_key=self._claves[self._actual])
        return self._clientes[self._actual]

    def _posicion(self, indice: int) -> str:
        """Cómo se nombra una key en el log: "2/3", nunca su valor."""
        return f"{indice + 1}/{len(self._claves)}"

    def _rotar(self, invalida: bool = False) -> bool:
        """Marca la key en uso como agotada (o como inválida, si `invalida`) y pasa a
        la siguiente que no esté ni agotada ni inválida. False si no queda ninguna."""
        (self._invalidas if invalida else self._agotadas).add(self._actual)
        descartadas = self._agotadas | self._invalidas
        for paso in range(1, len(self._claves)):
            indice = (self._actual + paso) % len(self._claves)
            if indice not in descartadas:
                self._log.warning(
                    "llm_gemini_rotar_clave",
                    detail=("La API rechazó una key: se sigue con la siguiente." if invalida else
                            "Se agotó la cuota diaria de una key: se sigue con la siguiente."),
                    motivo="invalida" if invalida else "agotada",
                    descartada=self._posicion(self._actual), nueva=self._posicion(indice),
                    disponibles=len(self._claves) - len(descartadas),
                )
                self._actual = indice
                return True
        return False

    def _config(self, max_tokens: int | None):
        """`max_tokens` None no se manda: la API usa el máximo del modelo."""
        types = self._types
        return types.GenerateContentConfig(
            temperature=self.temperature,
            max_output_tokens=max_tokens,
            response_mime_type="application/json",
            seed=self.seed,
            thinking_config=(types.ThinkingConfig(thinking_budget=0) if self._sin_razonamiento else None),
            # No hay funciones: sin esto el SDK avisa en el log en cada corrida.
            automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
            safety_settings=[
                types.SafetySetting(
                    category=getattr(types.HarmCategory, categoria),
                    threshold=types.HarmBlockThreshold.BLOCK_NONE,
                )
                for categoria in _CATEGORIAS_DE_SEGURIDAD
            ],
        )

    def _pausar(self) -> None:
        """La pausa entre pedidos, contada desde el anterior."""
        if self._ultimo_pedido is not None:
            restante = self.pausa_segundos - (time.monotonic() - self._ultimo_pedido)
            if restante > 0:
                time.sleep(restante)
        self._ultimo_pedido = time.monotonic()

    def _pedir(self, prompt: str, max_tokens: int | None) -> str:
        """Un pedido. Levanta `RespuestaVaciaGemini` si no vuelve texto."""
        self._pausar()
        respuesta = self._cliente().models.generate_content(
            model=self.model_id, contents=prompt, config=self._config(max_tokens),
        )
        self._auth_dudosa = None  # la API aceptó la key
        try:
            texto = respuesta.text
        except Exception:  # el SDK levanta si la respuesta no trae partes
            texto = None
        if not texto or not texto.strip():
            candidatos = getattr(respuesta, "candidates", None) or []
            motivo = getattr(candidatos[0], "finish_reason", None) if candidatos else None
            bloqueo = getattr(getattr(respuesta, "prompt_feedback", None), "block_reason", None)
            mensaje = (
                f"Gemini ('{self.model_id}') no devolvió texto (finish_reason={motivo}, "
                f"block_reason={bloqueo}): los filtros lo bloquearon o se cortó por tokens."
            )
            if bloqueo or str(motivo or "").rsplit(".", 1)[-1] in _MOTIVOS_DE_BLOQUEO:
                raise RespuestaBloqueadaGemini(mensaje)
            raise RespuestaVaciaGemini(mensaje)
        return texto

    def __call__(
        self, instruction: str, examples: list[tuple[str, str]], max_new_tokens: int | None = None,
    ) -> str:
        """La respuesta de Gemini. `examples` son los ``(entrada, respuesta)`` de
        los casos resueltos, de 0 a N, en el mismo bloque que con un modelo local.

        Raises:
            RespuestaVaciaGemini: Sin texto después de los reintentos.
            RuntimeError: Otro error de la API después de los reintentos.
        """
        self.load()
        prompt = _with_examples(instruction, examples)
        if self.max_new_tokens is None:
            max_tokens = max_new_tokens
        else:
            max_tokens = min(max_new_tokens or self.max_new_tokens, self.max_new_tokens)
        espera_base = max(self.pausa_segundos, 1.0)

        intento = 1
        esperado_cuota = 0.0
        while True:
            try:
                return self._pedir(prompt, max_tokens)
            except RespuestaBloqueadaGemini:
                self._log.warning("llm_gemini_bloqueada", detail="Bloqueada por contenido: no se reintenta.")
                raise
            except Exception as error:
                clave_invalida = _es_clave_invalida(error)
                if clave_invalida and self._auth_dudosa != self._actual:
                    # Primer rechazo de esta key: puede ser un fallo pasajero del lado de
                    # Google, así que se confirma con un segundo intento antes de descartarla.
                    self._auth_dudosa = self._actual
                    self._log.warning(
                        "llm_gemini_clave_dudosa", detail="La API rechazó una key: se confirma antes "
                        "de descartarla.", clave=self._posicion(self._actual),
                        espera_segundos=ESPERA_CONFIRMAR_CLAVE, error=self._sin_claves(error)[:300],
                    )
                    time.sleep(ESPERA_CONFIRMAR_CLAVE)
                    continue
                if clave_invalida:
                    # Confirmada: no vuelve a usarse en este run. Solo corta si no queda
                    # ninguna; si las que quedan están agotadas, espera la cuota.
                    if len(self._invalidas | {self._actual}) == len(self._claves):
                        posiciones = ", ".join(
                            self._posicion(i) for i in sorted(self._invalidas | {self._actual})
                        )
                        raise RuntimeError(
                            f"Todas las keys de Gemini ({len(self._claves)}) quedaron inválidas "
                            f"({posiciones}): no queda ninguna con la que seguir. Último error: "
                            f"{self._sin_claves(error)[:300]}"
                        ) from None
                    self._auth_dudosa = None
                    if self._rotar(invalida=True):
                        continue
                elif self._sin_razonamiento and _codigo(error) == 400:
                    # Un modelo que no razona (ej. gemini-flash-lite-latest) rechaza la
                    # opción con un 400 genérico, sin decir cuál: se sigue sin ella, y
                    # si vuelve a dar 400 ya es otra cosa.
                    self._sin_razonamiento = False
                    self._log.info("llm_gemini_sin_opcion_de_razonamiento", error=str(error)[:300])
                    continue
                if _es_permanente(error) and not clave_invalida:
                    raise RuntimeError(
                        f"Gemini ('{self.model_id}') rechazó el pedido ({_codigo(error)}) con la key "
                        f"{self._posicion(self._actual)}; reintentar no lo arregla: {error}"
                    ) from error
                if clave_invalida or _es_cuota_diaria(error):
                    # No cuenta como intento: la cuota vuelve sola, y cortar acá
                    # perdería todo lo que ya se hizo. Si queda otra key, se sigue
                    # con ella sin esperar (una inválida ya se rotó arriba).
                    if not clave_invalida and self._rotar():
                        continue
                    if esperado_cuota >= MAX_ESPERA_CUOTA_DIARIA:
                        raise RuntimeError(
                            f"La cuota diaria de Gemini ('{self.model_id}') sigue agotada en todas "
                            f"las keys que quedan ({len(self._claves) - len(self._invalidas)}) después de "
                            f"{MAX_ESPERA_CUOTA_DIARIA / 3600:.0f} horas: puede ser un modelo sin "
                            f"cuota en este nivel. Último error: {error}"
                        ) from error
                    self._log.warning(
                        "llm_gemini_cuota_diaria", detail="Se agotó la cuota diaria de todas las "
                        "keys que quedan: se vuelve a probar en una hora.",
                        claves=len(self._claves) - len(self._invalidas),
                        espera_segundos=SONDEO_CUOTA_DIARIA,
                    )
                    self._esperar_cuota()
                    esperado_cuota += SONDEO_CUOTA_DIARIA
                    # Se vuelven a probar las no inválidas, empezando por la última que
                    # falló: la que tenga cuota de nuevo sigue el run.
                    self._agotadas.clear()
                    if self._actual in self._invalidas:
                        self._actual = next(i for i in range(len(self._claves)) if i not in self._invalidas)
                    self._log.info("llm_gemini_cuota_reanudada", clave=self._posicion(self._actual))
                    continue
                if intento >= REINTENTOS:
                    if isinstance(error, RespuestaVaciaGemini):
                        raise
                    raise RuntimeError(
                        f"Falló el pedido a Gemini ('{self.model_id}') después de "
                        f"{REINTENTOS} intentos: {error}"
                    ) from error
                espera = espera_base * (2 ** intento)
                self._log.warning(
                    "llm_gemini_reintento", intento=intento, max_intentos=REINTENTOS,
                    espera_segundos=round(espera, 2), error=str(error)[:300],
                )
                time.sleep(espera)
                intento += 1

    def _sin_claves(self, error: Exception) -> str:
        """El texto del error sin el valor de ninguna key (por las dudas)."""
        texto = str(error)
        for clave in self._claves:
            texto = texto.replace(clave, "<key>")
        return texto

    def _esperar_cuota(self) -> None:
        """Espera `SONDEO_CUOTA_DIARIA` con un aviso cada `LATIDO_CUOTA_DIARIA`: sin
        él, una corrida en pausa no se distingue de una colgada."""
        inicio = time.monotonic()
        while True:
            restante = SONDEO_CUOTA_DIARIA - (time.monotonic() - inicio)
            if restante <= 0:
                return
            time.sleep(min(restante, LATIDO_CUOTA_DIARIA))
            restante = SONDEO_CUOTA_DIARIA - (time.monotonic() - inicio)
            if restante > 0:
                self._log.info("llm_gemini_cuota_latido", minutos_restantes=round(restante / 60, 1))
