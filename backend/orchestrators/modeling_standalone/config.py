"""
Lectura del archivo de configuración YAML: el bloque `modelo:` (lo que se corre) y
el bloque `run:` (metadata de trazabilidad, que este ejecutor no interpreta).

    run:                 # opcional; lo agrega el export de la API
      id_r: 12
    modelo:
      nombre: BERTopic   # name_mdl del catálogo
      id_mi: 3           # opcional, trazabilidad
      entrenar: true     # false: inferir con un modelo ya entrenado
      params:            # params_mi de la instancia, tal cual
        embeddings: sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2
        min_cluster_size: 15
"""

from dataclasses import dataclass
from pathlib import Path

import yaml

from lib.nlp_processor import ConfigEjecucion, obtener_clase, separar_config
from lib.nlp_processor.models import ModeloNoRegistrado


class ErrorDeConfiguracion(Exception):
    """Archivo de config inválido. Exit code 1."""


@dataclass(frozen=True)
class ConfigModelo:
    nombre: str
    clase: type
    id_mi: int | None
    entrenar: bool
    params: dict
    hiperparametros: dict
    ejecucion: ConfigEjecucion


def cargar_config(ruta_config: Path) -> tuple[ConfigModelo, dict]:
    """Lee el YAML y valida el bloque `modelo:` antes de tocar ningún dato.

    Devuelve `(config_modelo, config_data)`, este último con el YAML entero para
    leer `run:` (ver `metadata_run`).
    """
    if not ruta_config.is_file():
        raise ErrorDeConfiguracion(f"No se encontró el archivo de configuración: {ruta_config}")
    try:
        with ruta_config.open(encoding="utf-8") as f:
            data = yaml.safe_load(f)
    except yaml.YAMLError as e:
        raise ErrorDeConfiguracion(f"'{ruta_config}' no es YAML válido: {e}") from e

    if not isinstance(data, dict) or not isinstance(data.get("modelo"), dict):
        raise ErrorDeConfiguracion(f"'{ruta_config}' no tiene un bloque 'modelo:'.")
    bloque = data["modelo"]

    nombre = bloque.get("nombre")
    if not isinstance(nombre, str) or not nombre.strip():
        raise ErrorDeConfiguracion("Falta 'modelo.nombre' (el name_mdl del catálogo, por ejemplo BERTopic).")
    try:
        clase = obtener_clase(nombre)
    except ModeloNoRegistrado as e:
        raise ErrorDeConfiguracion(str(e)) from e

    entrenar = bloque.get("entrenar", True)
    if not isinstance(entrenar, bool):
        raise ErrorDeConfiguracion(f"'modelo.entrenar' tiene que ser true o false, no {entrenar!r}.")

    id_mi = bloque.get("id_mi")
    if id_mi is not None and (not isinstance(id_mi, int) or isinstance(id_mi, bool)):
        raise ErrorDeConfiguracion(f"'modelo.id_mi' tiene que ser un entero, no {id_mi!r}.")

    params = bloque.get("params") or {}
    if not isinstance(params, dict):
        raise ErrorDeConfiguracion("'modelo.params' tiene que ser un mapa clave: valor.")
    try:
        hiperparametros, ejecucion = separar_config(params)
    except ValueError as e:
        raise ErrorDeConfiguracion(str(e)) from e

    if entrenar:
        # Se construye una vez para validar los hiperparámetros ahora, antes de leer
        # el CSV y de calcular embeddings: un nombre mal escrito o un valor fuera de
        # rango tiene que aparecer al arrancar y como error de configuración.
        try:
            clase(**hiperparametros)
        # LookupError: el id de un prompt del modelo LLM que no está en el catálogo.
        except (TypeError, ValueError, FileNotFoundError, LookupError) as e:
            raise ErrorDeConfiguracion(f"Hiperparámetros inválidos para {nombre}: {e}") from e

    return ConfigModelo(
        nombre=nombre, clase=clase, id_mi=id_mi, entrenar=entrenar, params=params,
        hiperparametros=hiperparametros, ejecucion=ejecucion,
    ), data


def metadata_run(config_data: dict) -> dict:
    """El bloque `run:`, si está. Solo se copia al log y al manifiesto."""
    run = config_data.get("run")
    return run if isinstance(run, dict) else {}
