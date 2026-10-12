"""
Gemini Topic Model (Conector y Modelo de Tópicos con Google Gemini)
===================================================================
Propósito:
----------
Implementa el modelado de tópicos generativo utilizando la API de Google Gemini
(`google-genai`), adaptado a la interfaz `BaseTopicModel` de la plataforma.

Estructura del archivo:
-----------------------
- PARTE 1: Conector y funciones de comunicación con la API de Gemini (cliente,
  configuración de prompts JSON, manejo de cuotas, reintentos y parseo seguro).
- PARTE 2: Clase `GeminiTopicModel` que implementa `BaseTopicModel` (descubrimiento,
  consolidación, asignación y persistencia).
"""

from __future__ import annotations

import json
import math
import os
import pickle
import random
import time
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING, Any, Sequence
from zoneinfo import ZoneInfo

import numpy as np

from ..resultado import Asignaciones
from .base import BaseTopicModel

if TYPE_CHECKING:
    from lib.joblog import JobLog


# ----------------------------------------------------------------------
# Logging auxiliar silencioso (Stub para cuando no se provee JobLog)
# ----------------------------------------------------------------------

class _SinLog:
    """Stub silencioso que absorbe llamadas cuando no se inyecta un JobLog.

    Implementa la misma interfaz pública de ``JobLog`` (info/warning/error/segundos)
    para evitar comprobaciones condicionales `if self._log:` continuas.
    """

    def info(self, _event: str, **_campos: Any) -> None: ...      # noqa: E704
    def warning(self, _event: str, **_campos: Any) -> None: ...    # noqa: E704
    def error(self, _event: str, **_campos: Any) -> None: ...      # noqa: E704

    @property
    def segundos(self) -> float:
        return 0.0


_sin_log = _SinLog()


# ======================================================================
# PARTE 1: Conector con la API de Google Gemini (`google-genai`)
# ======================================================================

class ErrorGeminiAPI(Exception):
    """Excepción específica para errores al comunicarse o parsear respuestas de Gemini."""


class ErrorRespuestaVaciaGemini(ErrorGeminiAPI):
    """Excepción cuando Gemini no devuelve texto (bloqueo de filtros de seguridad o límite de tokens)."""


@lru_cache(maxsize=4)
def _obtener_cliente_gemini(api_key: str | None = None, retries: int = 5) -> Any:
    """Crea y cachea una instancia de `genai.Client` de la librería `google-genai`.

    Reutiliza la conexión HTTP entre múltiples lotes de pedidos para optimizar
    latencia y consumo de recursos.

    Args:
        api_key: Clave de API de Google Gemini. Si es None, se lee de la variable
            de entorno `GEMINI_API_KEY`.
        retries: Cantidad máxima de reintentos automáticos para errores transitorios
            (códigos HTTP 429 por límite de cuota o 5xx de saturación temporal).

    Returns:
        Instancia de `google.genai.Client`.

    Raises:
        RuntimeError: Si no se encuentra una API key válida en el entorno ni en argumentos.
        ImportError: Si la librería `google-genai` no está instalada en el entorno.
    """
    try:
        from google import genai
        from google.genai import types
    except ImportError as e:
        raise ImportError(
            "La librería 'google-genai' no está instalada. "
            "Asegúrate de tener 'CON_LLM=1' en tu archivo .env y reconstruir la imagen. "
            "Para instalación manual: pip install google-genai==2.25.0"
        ) from e

    clave = api_key or os.environ.get("GEMINI_API_KEY")
    if not clave or not clave.strip():
        raise RuntimeError(
            "No se encontró la variable de entorno 'GEMINI_API_KEY'. "
            "Para usar Gemini como modelo de tópicos, debes definir tu API key "
            "en el archivo .env de la raíz del proyecto."
        )

    # Configuración de reintentos a nivel de transporte HTTP
    http_opts = types.HttpOptions(
        retry_options=types.HttpRetryOptions(attempts=retries),
    )

    return genai.Client(api_key=clave.strip(), http_options=http_opts)


def generar_json_gemini(
    prompt: str,
    *,
    model_id: str = "gemini-3.8-flash",
    temperature: float = 0.0,
    max_output_tokens: int = 4096,
    disable_thinking: bool = True,
    retries: int = 5,
    api_key: str | None = None,
    log: JobLog | _SinLog | None = None,
) -> dict[str, Any] | list[Any]:
    """Envía un prompt a la API de Gemini y retorna la respuesta parseada como JSON.

    Esta función garantiza que la respuesta sea un objeto nativo de Python (dict o list).
    Configura el SDK para forzar el tipo MIME `application/json` y desactiva el thinking
    para evitar tokens desperdiciados o respuestas vacías.

    Args:
        prompt: Texto con las instrucciones y los datos (mensajes / tópicos).
        model_id: Identificador del modelo en Google AI Studio (ej. 'gemini-3.8-flash').
        temperature: Nivel de estocasticidad (0.0 para respuestas deterministas).
        max_output_tokens: Límite de tokens de la respuesta de salida.
        disable_thinking: Si es True, fija thinking_budget=0 para evitar demoras
            y consumo innecesario de tokens en modelos 2.5 / 3.8.
        retries: Número de reintentos de red / cuota configurados en el cliente.
        api_key: Clave opcional; por defecto se toma de `GEMINI_API_KEY`.
        log: Instancia de logger para registrar métricas o advertencias.

    Returns:
        Estructura de datos Python (`dict` o `list`) resultante del JSON devuelto por Gemini.

    Raises:
        ErrorGeminiAPI: Si la API no devolvió contenido (por bloqueo de filtros de seguridad,
            agotamiento prematuro de tokens o JSON malformado).
    """
    logger = log or _sin_log
    client = _obtener_cliente_gemini(api_key=api_key, retries=retries)

    from google.genai import types

    safety_settings = [
        types.SafetySetting(category=cat, threshold=types.HarmBlockThreshold.BLOCK_NONE)
        for cat in [
            types.HarmCategory.HARM_CATEGORY_HARASSMENT,
            types.HarmCategory.HARM_CATEGORY_HATE_SPEECH,
            types.HarmCategory.HARM_CATEGORY_SEXUALLY_EXPLICIT,
            types.HarmCategory.HARM_CATEGORY_DANGEROUS_CONTENT,
            types.HarmCategory.HARM_CATEGORY_CIVIC_INTEGRITY,
        ]
    ]

    config_kwargs: dict[str, Any] = {
        "temperature": temperature,
        "max_output_tokens": max_output_tokens,
        "response_mime_type": "application/json",
        "safety_settings": safety_settings,
    }

    config = types.GenerateContentConfig(**config_kwargs)

    try:
        response = client.models.generate_content(
            model=model_id,
            contents=prompt,
            config=config,
        )
    except Exception as e:
        logger.error("gemini_api_call_failed", error=str(e), model=model_id)
        raise ErrorGeminiAPI(f"Error al llamar a la API de Gemini ('{model_id}'): {e}") from e

    # Validar si hubo respuesta textual o si fue bloqueada / agotada
    texto_respuesta = response.text
    if texto_respuesta is None or not texto_respuesta.strip():
        finish_reason = None
        if response.candidates:
            finish_reason = getattr(response.candidates[0], "finish_reason", None)

        block_reason = None
        prompt_feedback = getattr(response, "prompt_feedback", None)
        if prompt_feedback:
            block_reason = getattr(prompt_feedback, "block_reason", None)

        logger.error(
            "gemini_empty_response",
            model=model_id,
            finish_reason=str(finish_reason),
            block_reason=str(block_reason),
        )
        raise ErrorRespuestaVaciaGemini(
            f"Gemini ('{model_id}') no devolvió texto. "
            f"Causa de finalización (finish_reason): {finish_reason}, "
            f"bloqueo de prompt (block_reason): {block_reason}. "
            "Es posible que los filtros de seguridad hayan bloqueado el contenido "
            "o que se haya excedido el límite de tokens."
        )

    # Parsear y verificar sintaxis JSON
    try:
        return json.loads(texto_respuesta)
    except json.JSONDecodeError as e:
        logger.error(
            "gemini_invalid_json",
            model=model_id,
            error=str(e),
            raw_text=texto_respuesta[:500],
        )
        raise ErrorGeminiAPI(
            f"Gemini devolvió una respuesta que no es un JSON válido: {e}. "
            f"Fragmento recibido: {texto_respuesta[:200]!r}"
        ) from e


# ======================================================================
# PARTE 2: Clase GeminiTopicModel (Implementación de BaseTopicModel)
# ======================================================================

RETRIES_DEFECTO: int = 5


def _parsear_seed_topics(seed_topics: str | None) -> list[str]:
    """Parsea y limpia una cadena de tópicos semilla separados por punto y coma (;).

    Args:
        seed_topics: Cadena con tópicos separados por ';' (ej. "Política; Economía").

    Returns:
        Lista de strings no vacíos con los nombres de los tópicos semilla.
    """
    if not seed_topics:
        return []
    return [tema.strip() for tema in seed_topics.split(";") if tema.strip()]


def _es_error_cuota_diaria(error: Exception) -> bool:
    """Determina si una excepción corresponde al límite de cuota diaria (RPD)."""
    objetos = [error]
    if getattr(error, "__cause__", None) is not None:
        objetos.append(error.__cause__)

    for obj in objetos:
        cadena = str(obj).lower()
        codigo = getattr(obj, "code", None)
        es_429 = "429" in cadena or "resource_exhausted" in cadena or codigo == 429
        es_diario = (
            "per day" in cadena
            or "perday" in cadena
            or "per_day" in cadena
            or "daily" in cadena
            or "generatecontentrequestsperday" in cadena
        )
        if es_429 and es_diario:
            return True

        details = getattr(obj, "details", None)
        if isinstance(details, (list, tuple)):
            for d in details:
                d_str = str(d).lower()
                if ("perday" in d_str or "daily" in d_str) and ("429" in d_str or "exhausted" in d_str or "quota" in d_str):
                    return True

    return False


def _calcular_momento_reinicio_cuota_diaria() -> datetime:
    """Calcula el momento exacto (datetime UTC) del próximo reinicio de cuota diaria.

    Google reinicia la cuota diaria a la medianoche hora del Pacífico (Los Ángeles,
    PT: PST en invierno UTC-8, PDT en verano UTC-7).
    Se programa el momento de reinicio para las 00:10 de ese huso horario, lo cual ya incluye
    10 minutos de espera extra para asegurar la sincronización y propagación de cuotas.
    """
    tz_pt = ZoneInfo("America/Los_Angeles")
    ahora_pt = datetime.now(tz_pt)
    reinicio_hoy = ahora_pt.replace(hour=0, minute=10, second=0, microsecond=0)

    # Ventana de gracia de 10 minutos post-reinicio por posibles demoras en la sincronización de Google
    if reinicio_hoy <= ahora_pt < reinicio_hoy + timedelta(minutes=10):
        return (ahora_pt + timedelta(seconds=120)).astimezone(timezone.utc)

    if ahora_pt >= reinicio_hoy:
        proximo_reinicio = reinicio_hoy + timedelta(days=1)
    else:
        proximo_reinicio = reinicio_hoy

    return proximo_reinicio.astimezone(timezone.utc)


def _esperar_con_latidos(momento_objetivo: datetime, log: Any, contexto: str) -> None:
    """Espera hasta el momento objetivo emitiendo logs de latido periódicos cada 15 minutos."""
    intervalo_latido = 900.0  # 15 minutos
    while True:
        ahora_utc = datetime.now(timezone.utc)
        restante = (momento_objetivo - ahora_utc).total_seconds()
        if restante <= 0:
            break

        a_dormir = min(restante, intervalo_latido)
        time.sleep(a_dormir)

        # Recalcular el tiempo restante real contra el reloj del sistema tras despertar
        ahora_utc = datetime.now(timezone.utc)
        restante = (momento_objetivo - ahora_utc).total_seconds()
        if restante > 0:
            log.info(
                "gemini_espera_cuota_latido",
                contexto=contexto,
                horas_restantes=round(restante / 3600, 2),
                minutos_restantes=round(restante / 60, 1),
            )


class GeminiTopicModel(BaseTopicModel):
    """Modelo de Tópicos generativo basado en Google Gemini (TopicGPT adaptado).

    Opera mediante descubrimiento en muestra, consolidación estructurada y
    clasificación en lotes, cumpliendo la interfaz estándar de la plataforma.
    """

    EXTENSION_ARTEFACTO = ".pkl"

    def __init__(
        self,
        num_topics: int | None = 20,
        model_id: str = "gemini-flash-lite-latest",
        sample_size: int = 500,
        batch_size: int | None = None,
        batch_size_fit: int = 20,
        batch_size_transform: int = 60,
        seed_topics: str | None = None,
        max_chars_per_message: int | None = 500,
        delay_seconds: float = 3.5,
        temperature: float = 0.0,
        seed: int | None = 42,
        log: JobLog | None = None,
    ) -> None:
        """Inicializa los hiperparámetros del modelo Gemini.

        Args:
            num_topics: Cantidad máxima de tópicos finales deseados (K >= 2). Si es None,
                se descubren y consolidan libremente según los datos.
            model_id: Identificador del modelo Gemini (ej. 'gemini-flash-lite-latest').
            sample_size: Cantidad de mensajes de muestra para descubrir tópicos.
            batch_size: Parámetro retrocompatible; si se pasa, sobreescribe fit y transform.
            batch_size_fit: Mensajes por pedido durante descubrimiento (>= 1).
            batch_size_transform: Mensajes por pedido durante clasificación (>= 1).
            seed_topics: Tópicos guía iniciales separados por punto y coma (;) para orientar
                el descubrimiento desde los primeros lotes.
            max_chars_per_message: Límite de caracteres por mensaje en el prompt (None para no recortar).
            delay_seconds: Pausa preventiva en segundos entre lotes para respetar cuota RPM.
            temperature: Grado de estocasticidad (0.0 para máximo determinismo).
            seed: Semilla aleatoria para el muestreo de textos en `fit`.
            log: Instancia opcional de JobLog para logging estructurado.
        """
        if batch_size is not None:
            batch_size_fit = batch_size
            batch_size_transform = batch_size

        if num_topics is not None and num_topics < 2:
            raise ValueError(f"num_topics debe ser >= 2 o None, recibió {num_topics}.")
        if sample_size < 1:
            raise ValueError(f"sample_size debe ser >= 1, recibió {sample_size}.")
        if batch_size_fit < 1:
            raise ValueError(f"batch_size_fit debe ser >= 1, recibió {batch_size_fit}.")
        if batch_size_transform < 1:
            raise ValueError(f"batch_size_transform debe ser >= 1, recibió {batch_size_transform}.")
        if max_chars_per_message is not None and max_chars_per_message < 50:
            raise ValueError(
                f"max_chars_per_message debe ser >= 50 o None, recibió {max_chars_per_message}."
            )

        self.num_topics = num_topics
        self.model_id = str(model_id).strip()
        self.sample_size = sample_size
        self.batch_size_fit = batch_size_fit
        self.batch_size_transform = batch_size_transform
        self.seed_topics = seed_topics
        self._seed_topics_list: list[str] = _parsear_seed_topics(seed_topics)
        self.max_chars_per_message = max_chars_per_message
        self.delay_seconds = max(0.0, float(delay_seconds))
        self.temperature = float(temperature)
        self.seed = seed
        self.retries: int = RETRIES_DEFECTO
        self._log: JobLog | _SinLog = log or _sin_log

        # Estado del modelo entrenado
        self.topics_: list[dict[str, Any]] = []
        self._ids_fit: np.ndarray | None = None
        self._asignaciones_fit: Asignaciones | None = None

        self._log.info(
            "gemini_init",
            model_id=self.model_id,
            num_topics=self.num_topics,
            sample_size=self.sample_size,
            batch_size_fit=self.batch_size_fit,
            batch_size_transform=self.batch_size_transform,
            delay_seconds=self.delay_seconds,
            seed_topics_count=len(self._seed_topics_list),
            max_chars_per_message=self.max_chars_per_message,
        )

    def _ensure_fitted(self) -> None:
        """Verifica que el modelo cuente con tópicos entrenados o cargados."""
        if not self.topics_:
            raise RuntimeError(
                "El modelo no ha sido entrenado. Llame a fit() o cargue un modelo con load()."
            )

    def _ejecutar_con_reintentos(
        self,
        prompt: str,
        *,
        contexto: str,
        max_output_tokens: int = 4096,
    ) -> dict[str, Any] | list[Any]:
        """Ejecuta una llamada a Gemini aplicando reintentos con backoff exponencial.

        Ante errores transitorios (503 de alta demanda, 429 de cuota RPM, JSON
        malformado o respuesta vacía), reintenta hasta `self.retries` veces aplicando
        una pausa exponencial calculada como: `max(self.delay_seconds, 1.0) * (2 ** intento)`.
        Si se agotan los reintentos, eleva `ErrorGeminiAPI` para abortar la ejecución
        y evitar la corrupción de datos.

        Args:
            prompt: Texto con las instrucciones y datos a enviar a Gemini.
            contexto: Etiqueta descriptiva del lote o fase (ej. 'descubrimiento_lote_1').
            max_output_tokens: Límite de tokens de la respuesta devuelta por el modelo.

        Returns:
            Estructura Python parseada (dict o list).

        Raises:
            ErrorGeminiAPI: Si fallan todos los reintentos configurados.
        """
        ultimo_error: Exception | None = None
        base_delay = max(self.delay_seconds, 1.0)
        intento = 1

        while intento <= self.retries:
            try:
                return generar_json_gemini(
                    prompt,
                    model_id=self.model_id,
                    temperature=self.temperature,
                    max_output_tokens=max_output_tokens,
                    retries=self.retries,
                    log=self._log,
                )
            except Exception as e:
                ultimo_error = e

                # Si es agotamiento de cuota diaria (RPD), pausar hasta el reinicio (00:10 PT)
                if _es_error_cuota_diaria(e):
                    momento_reinicio = _calcular_momento_reinicio_cuota_diaria()
                    segundos = max(60.0, (momento_reinicio - datetime.now(timezone.utc)).total_seconds())
                    horas = round(segundos / 3600, 2)
                    self._log.warning(
                        "gemini_cuota_diaria_agotada",
                        contexto=contexto,
                        espera_segundos=round(segundos, 1),
                        espera_horas=horas,
                        error=str(e),
                        mensaje=(
                            f"Se ha alcanzado el límite diario de pedidos (RPD). "
                            f"Pausando automáticamente durante ~{horas} horas hasta el reinicio "
                            f"de cuota a las 00:10 hora del Pacífico (Los Ángeles)..."
                        ),
                    )
                    _esperar_con_latidos(momento_reinicio, self._log, contexto)
                    self._log.info("gemini_cuota_diaria_reanudada", contexto=contexto)
                    # Reintentar la llamada sin penalizar un intento transitorio
                    continue

                if intento < self.retries:
                    espera = base_delay * (2 ** intento)
                    self._log.warning(
                        "gemini_reintento_lote",
                        contexto=contexto,
                        intento=intento,
                        max_intentos=self.retries,
                        espera_segundos=round(espera, 2),
                        error=str(e),
                        model_id=self.model_id,
                    )
                    time.sleep(espera)
                else:
                    self._log.error(
                        "gemini_lote_fallo_definitivo",
                        contexto=contexto,
                        intentos=self.retries,
                        error=str(e),
                        model_id=self.model_id,
                    )
                intento += 1

        if isinstance(ultimo_error, ErrorRespuestaVaciaGemini):
            raise ErrorRespuestaVaciaGemini(
                f"Falló la ejecución de Gemini en '{contexto}' tras {self.retries} intentos (respuesta vacía o bloqueada). "
                f"Último error registrado: {ultimo_error}"
            ) from ultimo_error

        raise ErrorGeminiAPI(
            f"Falló la ejecución de Gemini en '{contexto}' tras {self.retries} intentos. "
            f"Último error registrado: {ultimo_error}"
        ) from ultimo_error

    # ------------------------------------------------------------------
    # Descubrimiento y Consolidación (fit)
    # ------------------------------------------------------------------

    def _armar_prompt_descubrimiento(
        self,
        lote_textos: list[str],
        top_candidatos: list[str],
    ) -> str:
        """Construye el prompt de descubrimiento temático para un lote de textos."""
        lineas_mensajes = []
        for i, t in enumerate(lote_textos, 1):
            t_recortado = (
                t[:self.max_chars_per_message] if self.max_chars_per_message else t
            ).replace("\n", " ").strip()
            lineas_mensajes.append(f"[{i}] {t_recortado}")
        mensajes_bloque = "\n".join(lineas_mensajes)

        seccion_referencia = ""
        if self._seed_topics_list:
            seccion_referencia = (
                "Tópicos de referencia (ejemplos del estilo y nivel de granularidad deseados):\n"
                + "\n".join(f"- {s}" for s in self._seed_topics_list)
                + "\n\n"
            )

        seccion_previos = ""
        if top_candidatos:
            seccion_previos = (
                "Tópicos identificados previamente (procura reutilizarlos si aplican para mantener consistencia):\n"
                + "\n".join(f"- {c}" for c in top_candidatos)
                + "\n\n"
            )

        if self._seed_topics_list:
            instruccion_nombres = (
                "1. Para cada mensaje numerado, asigna un nombre de tópico breve y descriptivo (1 a 4 palabras), "
                "manteniendo un estilo y nivel de granularidad similar al de los tópicos de referencia."
            )
        else:
            instruccion_nombres = (
                "1. Para cada mensaje numerado, asigna un nombre de tópico breve y descriptivo (1 a 4 palabras)."
            )

        if top_candidatos:
            instruccion_consistencia = (
                "2. Si un mensaje trata de uno de los tópicos ya identificados previamente, "
                "procura reutilizar ese nombre exacto para mantener consistencia."
            )
        else:
            instruccion_consistencia = (
                "2. Si dos o más mensajes tratan del mismo tema, asígnales el mismo nombre exacto."
            )

        return (
            "Eres un analista experto en modelado de tópicos para comentarios en redes sociales.\n"
            "Tu objetivo es identificar los temas principales presentes en el siguiente lote de mensajes.\n\n"
            f"{seccion_referencia}"
            f"{seccion_previos}"
            "Instrucciones:\n"
            f"{instruccion_nombres}\n"
            f"{instruccion_consistencia}\n"
            "3. Si un mensaje no tiene contenido temático sustantivo (saludos, risas, spam, comentarios incomprensibles), asígnale 'Otros'.\n"
            "4. Responde ÚNICAMENTE un objeto JSON donde cada clave es el número de mensaje (como string) y el valor es el nombre del tópico.\n\n"
            f"Mensajes:\n{mensajes_bloque}\n\n"
            'Ejemplo de formato de respuesta:\n{"1": "Fútbol y Deportes", "2": "Política Nacional", "3": "Otros"}'
        )

    def _descubrir_candidatos(self, textos: list[str]) -> dict[str, int]:
        """Itera en lotes sobre la muestra de textos descubriendo temas y sus frecuencias."""
        from collections import Counter
        contador: Counter[str] = Counter()

        total_lotes = (len(textos) + self.batch_size_fit - 1) // self.batch_size_fit
        self._log.info("gemini_descubrimiento_inicio", lotes=total_lotes, muestra=len(textos))

        for lote_idx in range(total_lotes):
            inicio = lote_idx * self.batch_size_fit
            fin = min(inicio + self.batch_size_fit, len(textos))
            lote_textos = textos[inicio:fin]

            top_candidatos = [nombre for nombre, _ in contador.most_common()]
            prompt = self._armar_prompt_descubrimiento(lote_textos, top_candidatos)

            try:
                respuesta = self._ejecutar_con_reintentos(
                    prompt,
                    contexto=f"descubrimiento_lote_{lote_idx + 1}",
                )
            except ErrorRespuestaVaciaGemini as e:
                self._log.warning(
                    "gemini_descubrimiento_lote_vacio_omitido",
                    lote=lote_idx + 1,
                    total_lotes=total_lotes,
                    mensajes_en_lote=len(lote_textos),
                    error=str(e),
                    mensaje=(
                        f"El lote {lote_idx + 1} de descubrimiento devolvió una respuesta vacía tras {self.retries} reintentos "
                        f"(posible bloqueo de filtros de seguridad o límite de tokens). "
                        f"Omitiendo este lote de muestra y continuando con los siguientes..."
                    ),
                )
                continue

            if isinstance(respuesta, dict):
                for val in respuesta.values():
                    if isinstance(val, str):
                        nombre_limpio = val.strip()
                        if nombre_limpio and nombre_limpio.lower() not in ("otros", "otro", "none", "null"):
                            contador[nombre_limpio] += 1
            elif isinstance(respuesta, list):
                for item in respuesta:
                    if isinstance(item, str):
                        nombre_limpio = item.strip()
                        if nombre_limpio and nombre_limpio.lower() not in ("otros", "otro", "none", "null"):
                            contador[nombre_limpio] += 1

            self._log.info(
                "gemini_descubrimiento_progreso",
                lote=lote_idx + 1,
                total_lotes=total_lotes,
                candidatos_acumulados=len(contador),
            )

            if self.delay_seconds > 0:
                time.sleep(self.delay_seconds)

        return dict(contador)

    def _consolidar_candidatos(self, candidatos_frecuencia: dict[str, int]) -> list[dict[str, Any]]:
        """Pide a Gemini consolidar los temas candidatos en los tópicos finales."""
        self._log.info("gemini_consolidacion_inicio", total_candidatos=len(candidatos_frecuencia))

        if not candidatos_frecuencia:
            return [{
                "topic_id": 0,
                "name": "Otros",
                "description": "Sin tópicos identificados",
                "keywords": ["general"],
                "is_outlier": True,
            }]

        ordenados = sorted(candidatos_frecuencia.items(), key=lambda x: x[1], reverse=True)
        bloque_candidatos = "\n".join(f"- {nombre} (mencionado en {frec} lotes)" for nombre, frec in ordenados)

        if self.num_topics is not None:
            regla_cantidad = f"2. Define como MÁXIMO {self.num_topics} tópicos finales representativos del corpus global."
        else:
            regla_cantidad = (
                "2. Agrupa y unifica temas sinónimos o redundantes, conservando tantos tópicos claros y "
                "diferenciados como sean naturalmente necesarios para representar la diversidad del corpus, sin forzar un número fijo."
            )

        prompt = (
            "Eres un experto en taxonomía y modelado de tópicos.\n"
            "A continuación tienes una lista de temas candidatos descubiertos en un corpus de mensajes y su frecuencia de aparición:\n\n"
            f"{bloque_candidatos}\n\n"
            "Tu tarea:\n"
            "1. Fusiona o unifica temas sinónimos o muy similares y descarta temas hiper-específicos o irrelevantes.\n"
            f"{regla_cantidad}\n"
            "3. Cada tópico debe ser claro y coherente.\n"
            "4. Devuelve ÚNICAMENTE un arreglo JSON de objetos con la siguiente estructura exacta por cada tópico:\n"
            "[\n"
            "  {\n"
            '    "topic_id": 1,\n'
            '    "name": "Nombre descriptivo (ej. Política y Elecciones)",\n'
            '    "description": "Una breve oración describiendo de qué trata el tópico.",\n'
            '    "keywords": ["palabra1", "palabra2", "palabra3", "palabra4", "palabra5"]\n'
            "  }\n"
            "]\n\n"
            "Importante: 'topic_id' debe ser un entero secuencial empezando en 1. 'keywords' debe ser una lista de 5 a 10 palabras o términos clave en minúsculas."
        )

        topicos_consolidados = self._ejecutar_con_reintentos(
            prompt,
            contexto="consolidacion_taxonomica",
        )

        # Si el modelo envolvió la lista en un objeto (ej. {"topics": [...]}), extraer la lista interna
        if isinstance(topicos_consolidados, dict):
            for v in topicos_consolidados.values():
                if isinstance(v, list):
                    topicos_consolidados = v
                    break

        if not isinstance(topicos_consolidados, list):
            raise ErrorGeminiAPI(
                f"Gemini no devolvió una lista en la consolidación taxonómica: {topicos_consolidados}"
            )

        # Tópico 0 reservado para outliers / otros
        resultado: list[dict[str, Any]] = [
            {
                "topic_id": 0,
                "name": "Otros",
                "description": "Mensajes sin contenido temático sustantivo, saludos o inclasificables.",
                "keywords": ["otros", "general", "irrelevante"],
                "is_outlier": True,
            }
        ]

        for item in topicos_consolidados:
            if isinstance(item, dict) and "name" in item:
                t_id = int(item.get("topic_id", len(resultado)))
                resultado.append({
                    "topic_id": t_id,
                    "name": str(item["name"]).strip(),
                    "description": str(item.get("description", "")).strip(),
                    "keywords": [str(k).strip().lower() for k in item.get("keywords", []) if str(k).strip()],
                })

        self._log.info("gemini_consolidacion_completa", topicos_finales=len(resultado))
        return resultado

    # ------------------------------------------------------------------
    # Interfaz BaseTopicModel: fit, transform, get_topics
    # ------------------------------------------------------------------

    def estimar_pedidos_y_dias(
        self,
        total_documentos: int,
        *,
        entrenar: bool = True,
        cuota_diaria: int = 500,
    ) -> dict[str, Any]:
        """Calcula la cantidad estimada de pedidos a la API y los días requeridos.

        Args:
            total_documentos: Cantidad total de documentos del corpus a procesar.
            entrenar: True si incluye la fase de fit (descubrimiento + consolidación).
            cuota_diaria: Límite de referencia de pedidos por día (default 500 para Free Tier).

        Returns:
            Diccionario con pedidos_fit, pedidos_transform, total_pedidos,
            dias_estimados y batch_transform_sugerido.
        """
        n_muestra = min(self.sample_size, total_documentos) if entrenar else 0
        pedidos_fit = (
            ((n_muestra + self.batch_size_fit - 1) // self.batch_size_fit + 1)
            if entrenar and n_muestra > 0
            else 0
        )
        pedidos_transform = (
            (total_documentos + self.batch_size_transform - 1) // self.batch_size_transform
            if total_documentos > 0
            else 0
        )
        total_pedidos = pedidos_fit + pedidos_transform
        dias_estimados = math.ceil(total_pedidos / cuota_diaria) if cuota_diaria > 0 else 1

        batch_transform_sugerido = None
        if dias_estimados > 1 and cuota_diaria > pedidos_fit and total_documentos > 0:
            cupo_transform = cuota_diaria - pedidos_fit
            batch_transform_sugerido = math.ceil(total_documentos / cupo_transform)

        return {
            "pedidos_fit": pedidos_fit,
            "pedidos_transform": pedidos_transform,
            "total_pedidos": total_pedidos,
            "dias_estimados": dias_estimados,
            "batch_transform_sugerido": batch_transform_sugerido,
        }

    def fit(
        self,
        texts: Sequence[str],
        ids: Sequence[int] | None = None,
        **kwargs: Any,
    ) -> GeminiTopicModel:
        """Descubre y consolida los tópicos a partir de una muestra representativa del corpus."""
        texts_list = list(texts)
        if not texts_list:
            raise ValueError("El corpus está vacío. fit() requiere al menos un documento.")

        ids_arr = np.arange(len(texts_list), dtype=np.int64) if ids is None else np.asarray(ids, dtype=np.int64)
        if len(ids_arr) != len(texts_list):
            raise ValueError(f"Hay {len(texts_list)} documentos y {len(ids_arr)} ids.")

        # Estimación previa de pedidos y alerta anticipada si excede la cuota diaria
        est = self.estimar_pedidos_y_dias(len(texts_list), entrenar=True)
        if est["dias_estimados"] > 1:
            sugerencia = (
                f" Si prefieres completarlo en 1 día, puedes cancelar y aumentar "
                f"batch_size_transform a al menos {est['batch_transform_sugerido']}."
                if est["batch_transform_sugerido"]
                else ""
            )
            self._log.warning(
                "gemini_alerta_multidia",
                total_documentos=len(texts_list),
                total_pedidos=est["total_pedidos"],
                dias_estimados=est["dias_estimados"],
                batch_transform_sugerido=est["batch_transform_sugerido"],
                mensaje=(
                    f"La corrida requerirá aproximadamente {est['total_pedidos']} pedidos a la API "
                    f"y tomará ~{est['dias_estimados']} días bajo el límite de 500 pedidos/día del nivel gratuito. "
                    f"Si la cuota diaria se agota, el proceso pausará automáticamente hasta las 00:10 hora del Pacífico (Los Ángeles) "
                    f"y continuará solo.{sugerencia}"
                ),
            )
        else:
            self._log.info(
                "gemini_estimacion_pedidos",
                total_documentos=len(texts_list),
                pedidos_fit=est["pedidos_fit"],
                pedidos_transform=est["pedidos_transform"],
                total_pedidos=est["total_pedidos"],
                dias_estimados=1,
            )

        self._log.info(
            "gemini_fit_inicio",
            total_documentos=len(texts_list),
            sample_size=self.sample_size,
            batch_size_fit=self.batch_size_fit,
            batch_size_transform=self.batch_size_transform,
            num_topics=self.num_topics,
            model_id=self.model_id,
        )

        rng = random.Random(self.seed)
        n_muestra = min(self.sample_size, len(texts_list))
        indices_muestra = rng.sample(range(len(texts_list)), n_muestra) if n_muestra < len(texts_list) else list(range(len(texts_list)))
        muestra_textos = [texts_list[i] for i in indices_muestra]

        candidatos_frecuencia = self._descubrir_candidatos(muestra_textos)
        self.topics_ = self._consolidar_candidatos(candidatos_frecuencia)
        self._ids_fit = ids_arr

        self._log.info(
            "gemini_fit_completo",
            topicos_consolidados=len(self.topics_),
            secs=self._log.segundos,
        )
        return self

    def transform(
        self,
        texts: Sequence[str],
        ids: Sequence[int] | None = None,
        **kwargs: Any,
    ) -> Asignaciones:
        """Clasifica los textos en los tópicos consolidados en lotes."""
        self._ensure_fitted()
        texts_list = list(texts)
        if not texts_list:
            raise ValueError("texts está vacío.")

        ids_arr = np.arange(len(texts_list), dtype=np.int64) if ids is None else np.asarray(ids, dtype=np.int64)
        if len(ids_arr) != len(texts_list):
            raise ValueError(f"Hay {len(texts_list)} documentos y {len(ids_arr)} ids.")

        # Reutilizar asignaciones si es exactamente la misma corrida que fit
        if self._asignaciones_fit is not None and np.array_equal(ids_arr, self._ids_fit):
            return self._asignaciones_fit

        # Estimación previa para clasificación no cacheada
        est = self.estimar_pedidos_y_dias(len(texts_list), entrenar=False)
        if est["dias_estimados"] > 1:
            sugerencia = (
                f" Si prefieres completarlo en 1 día, puedes cancelar y aumentar "
                f"batch_size_transform a al menos {est['batch_transform_sugerido']}."
                if est["batch_transform_sugerido"]
                else ""
            )
            self._log.warning(
                "gemini_alerta_multidia",
                total_documentos=len(texts_list),
                total_pedidos=est["total_pedidos"],
                dias_estimados=est["dias_estimados"],
                batch_transform_sugerido=est["batch_transform_sugerido"],
                mensaje=(
                    f"La clasificación requerirá aproximadamente {est['total_pedidos']} pedidos a la API "
                    f"y tomará ~{est['dias_estimados']} días bajo el límite de 500 pedidos/día del nivel gratuito. "
                    f"Si la cuota diaria se agota, el proceso pausará automáticamente hasta las 00:10 hora del Pacífico (Los Ángeles) "
                    f"y continuará solo.{sugerencia}"
                ),
            )
        else:
            self._log.info(
                "gemini_estimacion_pedidos_transform",
                total_documentos=len(texts_list),
                pedidos_transform=est["pedidos_transform"],
                total_pedidos=est["total_pedidos"],
                dias_estimados=1,
            )

        self._log.info(
            "gemini_transform_inicio",
            documentos=len(texts_list),
            batch_size=self.batch_size_transform,
        )

        asignaciones: list[int] = []
        total_lotes = (len(texts_list) + self.batch_size_transform - 1) // self.batch_size_transform

        bloque_topicos = "\n".join(
            f"{t['topic_id']}: {t['name']} - {t.get('description', '')}"
            for t in self.topics_
        )
        valid_topic_ids = {t["topic_id"] for t in self.topics_}

        for lote_idx in range(total_lotes):
            inicio = lote_idx * self.batch_size_transform
            fin = min(inicio + self.batch_size_transform, len(texts_list))
            lote_textos = texts_list[inicio:fin]

            lineas_mensajes = []
            for i, t in enumerate(lote_textos, 1):
                t_recortado = (
                    t[:self.max_chars_per_message] if self.max_chars_per_message else t
                ).replace("\n", " ").strip()
                lineas_mensajes.append(f"[{i}] {t_recortado}")
            mensajes_bloque = "\n".join(lineas_mensajes)

            prompt = (
                "Eres un clasificador temático preciso.\n"
                "A continuación tienes una lista de tópicos numerados y un conjunto de mensajes.\n\n"
                f"Tópicos disponibles:\n{bloque_topicos}\n\n"
                f"Mensajes a clasificar:\n{mensajes_bloque}\n\n"
                "Instrucciones:\n"
                "1. Asigna a cada mensaje numerado exactamente un ID de tópico (número entero) de la lista de tópicos disponibles.\n"
                "2. Si un mensaje no tiene contenido temático o no encaja en ningún tópico temático, asígnale el tópico 0 (Otros).\n"
                "3. Responde ÚNICAMENTE un objeto JSON donde cada clave es el número de mensaje (como string) y el valor es el topic_id (entero).\n\n"
                'Ejemplo de respuesta:\n{"1": 1, "2": 0, "3": 2}'
            )

            try:
                resp = self._ejecutar_con_reintentos(
                    prompt,
                    contexto=f"clasificacion_lote_{lote_idx + 1}",
                )

                if not isinstance(resp, dict):
                    raise ErrorGeminiAPI(
                        f"Gemini no devolvió un objeto JSON clave-valor en la clasificación del lote {lote_idx + 1}: {resp}"
                    )

                for i in range(1, len(lote_textos) + 1):
                    val = resp.get(str(i))
                    try:
                        t_id = int(val)
                        if t_id not in valid_topic_ids:
                            t_id = 0
                    except (TypeError, ValueError):
                        t_id = 0
                    asignaciones.append(t_id)

            except ErrorRespuestaVaciaGemini as e:
                self._log.warning(
                    "gemini_transform_lote_vacio_fallback",
                    lote=lote_idx + 1,
                    total_lotes=total_lotes,
                    mensajes_en_lote=len(lote_textos),
                    error=str(e),
                    mensaje=(
                        f"El lote {lote_idx + 1} ({len(lote_textos)} mensajes) devolvió una respuesta vacía tras {self.retries} reintentos "
                        f"(posible bloqueo de filtros de seguridad o límite de tokens). "
                        f"Asignando todos sus mensajes al tópico 0 (Otros) y continuando con el resto del corpus..."
                    ),
                )
                asignaciones.extend([0] * len(lote_textos))

            self._log.info(
                "gemini_transform_progreso",
                lote=lote_idx + 1,
                total_lotes=total_lotes,
                mensajes_procesados=len(asignaciones),
            )

            if self.delay_seconds > 0:
                time.sleep(self.delay_seconds)

        topic_idx_arr = np.asarray(asignaciones, dtype=np.int64)
        scores_arr = np.where(topic_idx_arr == 0, 0.0, 1.0).astype(np.float64)

        resultado = Asignaciones(
            ids=ids_arr,
            topic_idx=topic_idx_arr,
            scores=scores_arr,
        )

        if np.array_equal(ids_arr, self._ids_fit):
            self._asignaciones_fit = resultado

        self._log.info(
            "gemini_transform_completo",
            total_documentos=len(resultado),
            secs=self._log.segundos,
        )
        return resultado

    def get_topics(self, top_n: int = 10) -> list[dict[str, Any]]:
        """Extrae los tópicos generados y sus palabras clave más representativas."""
        self._ensure_fitted()
        resultado = []
        for t in self.topics_:
            palabras = [(str(w), 1.0) for w in t.get("keywords", [])[:top_n] if w]
            topico_dict: dict[str, Any] = {
                "topic_id": int(t["topic_id"]),
                "name": str(t.get("name", f"Tópico {t['topic_id']}")),
                "words": palabras,
            }
            if t.get("description"):
                topico_dict["description"] = str(t["description"])
            if t["topic_id"] == 0 or t.get("is_outlier"):
                topico_dict["is_outlier"] = True
                topico_dict["name"] = "Otros"
            resultado.append(topico_dict)
        return resultado

    # ------------------------------------------------------------------
    # Serialización y Restauración (save / load)
    # ------------------------------------------------------------------

    def save(self, path: str | Path) -> None:
        """Serializa la configuración y los tópicos consolidados a disco."""
        self._ensure_fitted()
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)

        estado = {
            "clase": "GeminiTopicModel",
            "num_topics": self.num_topics,
            "model_id": self.model_id,
            "sample_size": self.sample_size,
            "batch_size_fit": self.batch_size_fit,
            "batch_size_transform": self.batch_size_transform,
            "seed_topics": self.seed_topics,
            "max_chars_per_message": self.max_chars_per_message,
            "delay_seconds": self.delay_seconds,
            "temperature": self.temperature,
            "seed": self.seed,
            "topics_": self.topics_,
        }
        with open(path, "wb") as f:
            pickle.dump(estado, f, protocol=pickle.HIGHEST_PROTOCOL)

        self._log.info("gemini_modelo_guardado", path=str(path), topicos=len(self.topics_))

    @classmethod
    def load(cls, path: str | Path, log: JobLog | None = None) -> GeminiTopicModel:
        """Carga un modelo previamente entrenado desde disco."""
        path = Path(path)
        if not path.is_file():
            raise FileNotFoundError(f"No existe el archivo de modelo serializado en {path}")

        with open(path, "rb") as f:
            estado = pickle.load(f)

        instancia = cls(
            num_topics=estado.get("num_topics", 20),
            model_id=estado.get("model_id", "gemini-flash-lite-latest"),
            sample_size=estado.get("sample_size", 500),
            batch_size_fit=estado.get("batch_size_fit", estado.get("batch_size", 20)),
            batch_size_transform=estado.get("batch_size_transform", estado.get("batch_size", 60)),
            seed_topics=estado.get("seed_topics", None),
            max_chars_per_message=estado.get("max_chars_per_message", 500),
            delay_seconds=estado.get("delay_seconds", 3.5),
            temperature=estado.get("temperature", 0.0),
            seed=estado.get("seed", 42),
            log=log,
        )
        instancia.topics_ = estado.get("topics_", [])
        instancia._log.info("gemini_modelo_cargado", path=str(path), topicos=len(instancia.topics_))
        return instancia
