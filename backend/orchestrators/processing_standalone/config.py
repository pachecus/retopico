"""
Lectura del archivo de configuración YAML: el bloque `pipeline:` (que sí
usa este ejecutor) y el bloque `run:` (que NO usa — ver más abajo).
"""

import hashlib
import time
from pathlib import Path

import yaml

from lib.joblog import JobLog
from lib.preprocessing import apply, from_file_steps

# Texto de la prueba de arranque: toca fecha, número, hashtag, emoji, jerga y
# puntuación, para que cada paso tenga algo que procesar de verdad.
_TEXTO_DE_PRUEBA = "Prueba de arranque 20/09/2026 a las 14:30, xq #TodoBien 😀 tmb 3 veces!"


class ErrorDeConfiguracion(Exception):
    """Archivo de config inválido o con un paso no reconocido. Exit code 1."""


class ErrorAlInicializarPasos(Exception):
    """Algún paso no pudo correr sobre el texto de prueba (falta un modelo,
    una librería o una variable de entorno). Exit code 4."""


def cargar_config(ruta_config: Path) -> tuple[list[tuple[str, dict]], dict]:
    """Lee y parsea el archivo de configuración YAML, y resuelve `pipeline.steps`
    a la lista de `(modulo, params)` que espera `apply()`.

    Se eligió YAML (y no JSON) como único formato soportado: permite
    comentarios (útiles para documentar por qué una corrida de cluster usa
    tal lista de stopwords o tal librería de ortografía) y es más legible en
    listas anidadas como `pipeline.steps` que el JSON equivalente, a costa de
    una dependencia extra (`PyYAML`, ver requirements.txt de esta carpeta).
    Un solo formato, sin soportar los dos, para no duplicar lógica de parseo
    ni tener dos convenciones de configuración conviviendo en el proyecto.

    Devuelve `(pasos, config_data)`: `config_data` es el dict completo ya
    parseado, para que el caller pueda leer otras claves de nivel superior
    (como `run:`, ver `metadata_run`) sin volver a abrir el archivo.
    """
    if not ruta_config.is_file():
        raise ErrorDeConfiguracion(f"No se encontró el archivo de configuración: {ruta_config}")

    try:
        with ruta_config.open(encoding="utf-8") as f:
            data = yaml.safe_load(f)
    except yaml.YAMLError as e:
        raise ErrorDeConfiguracion(
            f"El archivo de configuración '{ruta_config}' no es YAML válido: {e}"
        ) from e

    try:
        return from_file_steps(data), data
    except ValueError as e:
        raise ErrorDeConfiguracion(str(e)) from e


def huella_config(pasos: list[tuple[str, dict]]) -> str:
    """Hash de los pasos resueltos (no del archivo: un comentario o el
    `exportado_el` del bloque `run:` no cambian el procesamiento). Se guarda
    en el checkpoint para no reanudar un parcial con otro pipeline.
    """
    contenido = yaml.safe_dump([list(paso) for paso in pasos], sort_keys=True, allow_unicode=True)
    return hashlib.sha256(contenido.encode("utf-8")).hexdigest()


def probar_pasos(pasos: list[tuple[str, dict]], log: JobLog) -> float:
    """Corre el pipeline una vez sobre un texto de prueba, antes de abrir el
    CSV. Los pasos cargan sus modelos/diccionarios en el primer mensaje: si
    algo falta (el modelo de spaCy, un modelo de HuggingFace que no se bajó
    en el setup, la API key de Gemini), sin esta prueba fallaría CADA
    mensaje y la corrida recorrería millones de filas produciendo columnas
    vacías hasta agotar el tiempo del job.

    Devuelve los segundos que tardó (sobre todo carga de modelos).
    """
    inicio = time.monotonic()
    for indice, (modulo, params) in enumerate(pasos):
        try:
            apply(_TEXTO_DE_PRUEBA, [(modulo, params)])
        except Exception as e:
            raise ErrorAlInicializarPasos(
                f"El paso #{indice} ('{modulo}') falló sobre el texto de prueba: "
                f"{type(e).__name__}: {e}"
            ) from e
    segundos = round(time.monotonic() - inicio, 1)
    log.info("prueba_de_arranque_ok", secs_carga=segundos)
    return segundos


def metadata_run(config_data: dict) -> dict:
    """Lee el bloque `run:` del YAML (id_r, desc_r, id_pp, id_ss,
    preprocesamiento_ya_aplicado, exportado_el — ver el endpoint de export
    en la API), si está presente.

    Este ejecutor NO usa nada de acá para decidir cómo procesar: solo lo
    pasa a `JobLog` como metadata de la corrida (trazabilidad — para poder
    ver en el log standalone a qué `run.id_r` de la base corresponde, sin
    tener que abrir la base). `pipeline.steps` sigue siendo la única fuente
    de verdad de qué hacer; este bloque es opaco acá a propósito, así el
    endpoint de export lo puede extender (por ejemplo con `id_mi` cuando se
    mergee `ModelInstance`, ver el informe) sin que este ejecutor tenga que
    aprender nada nuevo.

    Devuelve `{}` si el YAML no trae bloque `run:` (por ejemplo, el
    `examples/pipeline.yaml` de este directorio, que es solo para probar el
    ejecutor sin pasar por el endpoint de export).
    """
    run = config_data.get("run")
    return run if isinstance(run, dict) else {}


def advertir_si_autocorrect(pasos: list[tuple[str, dict]], log: JobLog) -> None:
    """`autocorrect` puede necesitar descargar diccionario desde una URL
    externa la primera vez que se instancia para un idioma no embebido (ver
    steps/normalize_orthography.py). Si el cluster no tiene salida a
    internet, eso falla recién ahí, no acá — pero al menos queda avisado
    antes de arrancar a procesar en vez de aparecer como un error críptico a
    mitad del primer lote.
    """
    for modulo, params in pasos:
        if modulo == "normalize_orthography" and params.get("libreria") == "autocorrect":
            log.warning(
                "aviso_autocorrect",
                detalle=(
                    "normalize_orthography con libreria=autocorrect necesita el "
                    "diccionario del idioma, que 'run.sh --setup' descarga dentro del "
                    "venv. Si esa descarga falló en el setup, lo va a intentar ahora "
                    "desde una URL externa (IPFS/Dropbox) y, sin salida a internet, la "
                    "prueba de arranque corta la corrida con código 4."
                ),
                idioma=params.get("idioma", "es"),
            )
