"""
Prompts del modelo de tópicos LLM
=================================
Propósito:
----------
Los prompts de `LLMTopicModel` (`lib/nlp_processor/models/llm.py`) viven en
archivos, no en el código: cambian mucho más que el método, y se crean y se
eligen desde el front. Este paquete los lista, los lee, los valida, los crea y
los borra. Lo usan la API (que los crea y borra), el modelo (que los lee) y el
ejecutor del cluster (que los recibe completos dentro de la configuración).

    catalogo/
        <id>.yaml     un prompt: las consignas de las tres fases y sus ejemplos

El catálogo no se versiona en git: arranca vacío y los prompts se comparten por
fuera del repo. Para sumar uno, alcanza con copiar su `.yaml` a `catalogo/` o
importarlo (`importar`, que usa el front).

Un prompt es un juego de tres fases (descubrimiento, consolidación,
asignación), porque están acopladas: la consolidación espera lo que produce el
descubrimiento. Cada fase tiene:

- `consigna`: el texto que se le pasa al LLM, con variables entre llaves que
  se reemplazan con los datos (ver `VARIABLES`). Sólo se reemplazan esas, así
  que un JSON de ejemplo dentro de la consigna se escribe tal cual.
- `ejemplo_entrada` y `ejemplo_respuesta`: un caso resuelto, que sólo se usa
  con modelos base (`prompt_format="completion"`). La respuesta tiene que ser
  JSON válido.

Los prompts son inmutables: no se editan. "Modificar" uno es crear otro, que
guarda en `basado_en` de cuál salió. Así un run siempre se puede rastrear al
texto exacto con el que corrió.

Sólo usa la librería estándar y PyYAML, a propósito: lo importa la API, cuya
imagen no tiene torch ni numpy.
"""

from __future__ import annotations

import json
import os
import re
import unicodedata
from datetime import datetime
from pathlib import Path
from typing import Any

import yaml

CATALOGO = Path(__file__).resolve().parent / "catalogo"

FASES = ("descubrimiento", "consolidacion", "asignacion")

# Variables que cada consigna tiene que tener, y que se reemplazan al usarla.
VARIABLES: dict[str, tuple[str, ...]] = {
    "descubrimiento": ("topicos", "mensajes"),
    "consolidacion": ("candidatos", "k"),
    "asignacion": ("topicos", "otros", "mensajes"),
}

_CAMPOS_FASE = ("consigna", "ejemplo_entrada", "ejemplo_respuesta")
_ID_VALIDO = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")


class PromptInvalido(ValueError):
    """El contenido de un prompt no cumple el formato. `errores` los lista todos."""

    def __init__(self, errores: list[str]) -> None:
        super().__init__("Prompt inválido: " + "; ".join(errores))
        self.errores = errores


class PromptNoEncontrado(LookupError):
    pass


class PromptYaExiste(FileExistsError):
    pass


def _directorio(directorio: str | Path | None) -> Path:
    return Path(directorio) if directorio is not None else CATALOGO


def id_desde_nombre(nombre: str) -> str:
    """`"TopicGPT en español"` -> `"topicgpt-en-espanol"`."""
    sin_tildes = unicodedata.normalize("NFKD", nombre).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", sin_tildes.lower()).strip("-")


def validar(prompt: Any) -> None:
    """Chequea el formato completo de un prompt.

    Raises:
        PromptInvalido: Con todos los errores encontrados, no sólo el primero.
    """
    if not isinstance(prompt, dict):
        raise PromptInvalido(["el prompt tiene que ser un objeto"])

    errores: list[str] = []
    if not isinstance(prompt.get("nombre"), str) or not prompt["nombre"].strip():
        errores.append("falta 'nombre'")
    if "id" in prompt and not (isinstance(prompt["id"], str) and _ID_VALIDO.match(prompt["id"])):
        errores.append(f"'id' inválido: {prompt['id']!r} (minúsculas, números y guiones)")

    fases = prompt.get("fases")
    if not isinstance(fases, dict):
        raise PromptInvalido(errores + ["falta 'fases'"])

    for fase in FASES:
        datos = fases.get(fase)
        if not isinstance(datos, dict):
            errores.append(f"falta la fase '{fase}'")
            continue
        for campo in _CAMPOS_FASE:
            if not isinstance(datos.get(campo), str) or not datos[campo].strip():
                errores.append(f"{fase}: falta '{campo}'")
        consigna = datos.get("consigna")
        if isinstance(consigna, str):
            faltan = [v for v in VARIABLES[fase] if "{" + v + "}" not in consigna]
            if faltan:
                errores.append(
                    f"{fase}: a la consigna le faltan las variables "
                    + ", ".join("{" + v + "}" for v in faltan)
                )
        respuesta = datos.get("ejemplo_respuesta")
        if isinstance(respuesta, str) and respuesta.strip():
            try:
                json.loads(respuesta)
            except json.JSONDecodeError as e:
                errores.append(f"{fase}: 'ejemplo_respuesta' no es JSON válido ({e.msg})")
    extra = sorted(set(fases) - set(FASES))
    if extra:
        errores.append("fases desconocidas: " + ", ".join(extra))

    if errores:
        raise PromptInvalido(errores)


def renderizar(consigna: str, **valores: Any) -> str:
    """Reemplaza `{variable}` por su valor, sólo para las variables pasadas.
    El resto de las llaves (un JSON de ejemplo) queda tal cual.
    """
    for nombre, valor in valores.items():
        consigna = consigna.replace("{" + nombre + "}", str(valor))
    return consigna


def listar(directorio: str | Path | None = None) -> list[dict[str, Any]]:
    """Los prompts del catálogo, sin las fases, ordenados por fecha de creación.

    Un archivo que no se puede leer o no es válido aparece con `error`, en vez
    de esconderse: así se nota un YAML mal copiado.
    """
    carpeta = _directorio(directorio)
    if not carpeta.is_dir():
        return []
    resultado = []
    for archivo in sorted(carpeta.glob("*.yaml")):
        resumen: dict[str, Any] = {"id": archivo.stem}
        try:
            prompt = leer(archivo.stem, carpeta)
            resumen.update({k: prompt.get(k) for k in ("nombre", "descripcion", "basado_en", "creado")})
        except (PromptInvalido, PromptNoEncontrado, yaml.YAMLError) as e:
            # PromptNoEncontrado: un nombre de archivo que no es un id válido
            # (ej. "Mi prompt.yaml" copiado a mano).
            resumen["error"] = str(e)
        resultado.append(resumen)
    return sorted(resultado, key=lambda p: str(p.get("creado") or ""))


def leer(id_prompt: str, directorio: str | Path | None = None) -> dict[str, Any]:
    """Lee y valida un prompt del catálogo.

    Raises:
        PromptNoEncontrado: Si no hay un archivo con ese id.
        PromptInvalido: Si el archivo no cumple el formato.
    """
    if not _ID_VALIDO.match(id_prompt or ""):
        raise PromptNoEncontrado(f"Id de prompt inválido: {id_prompt!r}")
    archivo = _directorio(directorio) / f"{id_prompt}.yaml"
    if not archivo.is_file():
        raise PromptNoEncontrado(
            f"No existe el prompt '{id_prompt}' en {archivo.parent}. "
            "Crealo desde el front o copiá su .yaml a esa carpeta."
        )
    with open(archivo, encoding="utf-8") as f:
        prompt = yaml.safe_load(f)
    validar(prompt)
    # El id es el nombre del archivo: si alguien lo renombró a mano, manda el archivo.
    prompt["id"] = id_prompt
    return prompt


def crear(
    nombre: str,
    fases: dict[str, Any],
    descripcion: str = "",
    basado_en: str | None = None,
    directorio: str | Path | None = None,
) -> dict[str, Any]:
    """Crea un prompt nuevo. El id sale del nombre y nunca pisa uno existente.

    Raises:
        PromptInvalido: Si el contenido no cumple el formato.
        PromptYaExiste: Si ya hay un prompt con ese id (cambiar el nombre).
        PromptNoEncontrado: Si `basado_en` no existe.
    """
    carpeta = _directorio(directorio)
    if basado_en is not None:
        leer(basado_en, carpeta)
    prompt = {
        "id": id_desde_nombre(nombre or ""),
        "nombre": (nombre or "").strip(),
        "descripcion": (descripcion or "").strip(),
        "basado_en": basado_en,
        "creado": datetime.now().isoformat(timespec="seconds"),
        # Sólo los campos conocidos, y en un orden fijo en el archivo. Una fase
        # que no vino se deja afuera, para que `validar` diga "falta la fase".
        "fases": {
            fase: {campo: fases[fase].get(campo) for campo in _CAMPOS_FASE}
            if isinstance(fases[fase], dict) else fases[fase]
            for fase in FASES if fase in fases
        } if isinstance(fases, dict) else fases,
    }
    if not prompt["id"]:
        raise PromptInvalido(["el nombre tiene que tener al menos una letra o número"])
    validar(prompt)

    carpeta.mkdir(parents=True, exist_ok=True)
    archivo = carpeta / f"{prompt['id']}.yaml"
    try:
        # "x": falla si el archivo existe, sin carrera entre chequear y escribir.
        with open(archivo, "x", encoding="utf-8") as f:
            f.write(a_yaml(prompt))
    except FileExistsError as e:
        raise PromptYaExiste(
            f"Ya existe un prompt con id '{prompt['id']}'. Los prompts no se editan: "
            "usá otro nombre."
        ) from e
    return prompt


def a_yaml(prompt: dict[str, Any]) -> str:
    """El prompt como texto YAML, con las consignas en bloques legibles. Es el
    formato de los archivos del catálogo y el que se baja para compartir."""
    return yaml.dump(prompt, Dumper=_Dumper, allow_unicode=True, sort_keys=False, width=100)


def importar(texto: str, directorio: str | Path | None = None) -> dict[str, Any]:
    """Crea un prompt a partir del YAML de otro catálogo (el que se comparte por
    Drive). El id sale del nombre, como al crear uno, y `basado_en` se descarta:
    el prompt del que salió puede no estar en este catálogo.

    Raises:
        PromptInvalido: Si el texto no es un YAML de prompt válido.
        PromptYaExiste: Si ya hay un prompt con ese nombre.
    """
    try:
        datos = yaml.safe_load(texto)
    except yaml.YAMLError as e:
        raise PromptInvalido([f"el archivo no es YAML válido ({e.__class__.__name__})"]) from e
    if not isinstance(datos, dict):
        raise PromptInvalido(["el archivo no tiene el formato de un prompt"])
    return crear(
        datos.get("nombre") or "", datos.get("fases"),
        descripcion=datos.get("descripcion") or "", directorio=directorio,
    )


def borrar(id_prompt: str, directorio: str | Path | None = None) -> None:
    """Borra un prompt del catálogo. Chequear antes que ninguna instancia lo use
    es responsabilidad de quien llama (la API, que tiene la base).

    Raises:
        PromptNoEncontrado: Si no existe.
    """
    if not _ID_VALIDO.match(id_prompt or ""):
        raise PromptNoEncontrado(f"Id de prompt inválido: {id_prompt!r}")
    archivo = _directorio(directorio) / f"{id_prompt}.yaml"
    try:
        os.remove(archivo)
    except FileNotFoundError as e:
        raise PromptNoEncontrado(f"No existe el prompt '{id_prompt}'.") from e


class _Dumper(yaml.SafeDumper):
    """Escribe los textos de varias líneas como bloques `|`, legibles a mano,
    en vez de una sola línea con `\\n`.
    """


def _texto(dumper: yaml.SafeDumper, valor: str):
    if "\n" in valor:
        return dumper.represent_scalar("tag:yaml.org,2002:str", valor, style="|")
    return dumper.represent_scalar("tag:yaml.org,2002:str", valor)


_Dumper.add_representer(str, _texto)
