"""
Lectura del archivo de configuración YAML: el bloque `pipeline:` (que sí
usa este ejecutor) y el bloque `run:` (que NO usa — ver más abajo).
"""

from pathlib import Path

import yaml

from lib.joblog import JobLog
from lib.preprocessing import from_file_steps


class ErrorDeConfiguracion(Exception):
    """Archivo de config inválido o con un paso no reconocido. Exit code 1."""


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
                    "normalize_orthography con libreria=autocorrect puede necesitar "
                    "descargar un diccionario desde una URL externa (IPFS/Dropbox) la "
                    "primera vez que se instancia para el idioma configurado. Si este "
                    "cluster no tiene salida a internet, esto va a fallar en el primer "
                    "mensaje que pase por este paso. 'spellchecker' no tiene esta "
                    "dependencia porque empaqueta sus diccionarios."
                ),
                idioma=params.get("idioma", "es"),
            )
