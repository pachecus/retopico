"""
Componente: grid search de hiperparámetros. Una grilla es un conjunto de tareas
de entrenamiento que comparten corpus, pipeline y fuentes, con una instancia por
cada combinación de valores.

No hay tabla de grillas: las tareas de una misma grilla se reconocen por
`params_r["grilla"]`, que el backend ignora (ver `crud.mensajes_para_run`).

Acá va lo que no dibuja: leer los valores, combinarlos, nombrarlos y armar los
pasos del lote. La página es `pages/Grilla.py`.
"""

import io
import json
import math
import re
import tarfile
from itertools import product

from components.cluster import (
    EN_CLUSTER,
    EN_PC,
    HOST_SCP,
    HOST_SSH,
    LANZAR,
    PREPARAR_MODELOS,
    PUERTO_SCP,
    REMOTO_INPUT,
    REMOTO_OUTPUT,
    Paso,
    _local,
)

CLAVE_GRILLA = "grilla"
# Cada combinación es un job en el cluster y un .zip para importar. Es un freno
# contra una grilla de miles por error, no un límite del cluster: crear la grilla y
# preparar sus archivos va de a una tarea, así que una grande tarda minutos.
MAX_COMBINACIONES = 512
# `name_mi` es String(100).
MAX_NOMBRE = 100
NULO = "null"


def tipo_de(prop: dict) -> tuple[str, bool]:
    """Tipo base de un hiperparámetro del schema y si acepta null. Mismo criterio
    que el formulario de instancias en `pages/Modelos.py`."""
    crudo = prop.get("type", ["string"])
    tipos = [crudo] if isinstance(crudo, str) else crudo
    base = next((t for t in tipos if t != "null"), "string")
    return base, "null" in tipos or bool(prop.get("nullable", False))


def texto_inicial(prop: dict) -> str:
    """Con qué arranca el campo de un hiperparámetro: su default (entre comillas si es string),
    o `null` si no tiene y lo acepta."""
    tipo, acepta_null = tipo_de(prop)
    if "default" in prop:
        val = prop["default"]
        if val is None:
            return NULO if acepta_null else ""
        if tipo == "string":
            # Con comillas dobles adentro, entre simples: si no, el campo arranca con error.
            return f"'{val}'" if '"' in val and "'" not in val else f'"{val}"'
        return formatear(val)
    return NULO if acepta_null else ""


def formatear(valor) -> str:
    """Un valor como se escribe en el campo y se lee en el nombre."""
    if valor is None:
        return NULO
    if isinstance(valor, bool):
        return "true" if valor else "false"
    if isinstance(valor, float):
        # Sin redondear: `repr` es la forma más corta que vuelve al mismo valor.
        return repr(valor)
    return str(valor)


def parsear_strings(texto: str, acepta_null: bool) -> tuple[list, str | None]:
    """Los valores de texto escritos entre comillas simples o dobles (`"..."` o `'...'`),
    separados por comas. Reconoce `null` sin comillas como `None` y `""` como cadena vacía.
    Descarta comas finales o repetidas sin inyectar valores vacíos no deseados.
    """
    s = texto.strip()
    if not s:
        return [], "Poné al menos un valor."

    i = 0
    n = len(s)
    valores = []
    espera_coma = False

    while i < n:
        while i < n and s[i].isspace():
            i += 1
        if i >= n:
            break

        if s[i] == ",":
            i += 1
            espera_coma = False
            continue

        if espera_coma:
            return [], 'Separá los valores con coma: ej. "valor 1", "valor 2".'

        if s[i] in ('"', "'"):
            quote_char = s[i]
            i += 1
            inicio = i
            cierre = s.find(quote_char, inicio)
            if cierre == -1:
                return [], f"Comillas {quote_char} sin cerrar."
            val = s[inicio:cierre]
            i = cierre + 1
            if val not in valores:
                valores.append(val)
            espera_coma = True
        else:
            fin_token = s.find(",", i)
            if fin_token == -1:
                token = s[i:].strip()
                i = n
            else:
                token = s[i:fin_token].strip()
                i = fin_token

            if token.lower() == NULO:
                if not acepta_null:
                    return [], "No acepta null."
                if None not in valores:
                    valores.append(None)
                espera_coma = True
            else:
                return [], 'Cada valor de texto debe ir entre comillas: ej. "valor 1", "valor 2".'

    if not valores:
        return [], "Poné al menos un valor."
    return valores, None


def parsear_valores(texto: str, prop: dict) -> tuple[list, str | None]:
    """Los valores de un hiperparámetro escritos separados por coma. Devuelve
    `(valores, error)`: sin repetidos, en el orden en que se escribieron.

    Los textos deben ir entre comillas (`"..."` o `'...'`). `null` es automático, donde se acepta.
    """
    tipo, acepta_null = tipo_de(prop)
    if tipo == "string":
        return parsear_strings(texto, acepta_null)

    # `0,5` puede ser un decimal con coma o dos valores: no se adivina.
    if tipo == "number" and (pegado := re.search(r"[^,\s]*\d,\d[^,\s]*", texto)):
        return [], (
            f"'{pegado.group()}' es ambiguo: el decimal va con punto (`0.5`) y los "
            "valores se separan con coma y espacio (`0, 5`)."
        )

    partes = [p.strip() for p in texto.split(",")]
    partes = [p for p in partes if p]
    if not partes:
        return [], "Poné al menos un valor."

    valores = []
    for parte in partes:
        if parte.lower() == NULO:
            if not acepta_null:
                return [], "No acepta null."
            valor = None
        elif tipo == "integer":
            try:
                valor = int(parte)
            except ValueError:
                return [], f"'{parte}' no es un entero."
        elif tipo == "number":
            try:
                valor = float(parte)
            except ValueError:
                return [], f"'{parte}' no es un número (el decimal va con punto)."
            # float() acepta `nan` e `inf`, que no son JSON válido.
            if not math.isfinite(valor):
                return [], f"'{parte}' no es un número finito."
        else:
            valor = parte

        if valor is not None and tipo in ("integer", "number"):
            if "minimum" in prop and valor < prop["minimum"]:
                return [], f"{parte} es menor que el mínimo ({formatear(prop['minimum'])})."
            if "maximum" in prop and valor > prop["maximum"]:
                return [], f"{parte} es mayor que el máximo ({formatear(prop['maximum'])})."
        if valor not in valores:
            valores.append(valor)
    return valores, None


def barridos(valores: dict[str, list]) -> list[str]:
    """Los hiperparámetros con más de un valor: los que distinguen una combinación de otra."""
    return [clave for clave, lista in valores.items() if len(lista) > 1]


def cantidad(valores: dict[str, list]) -> int:
    total = 1
    for lista in valores.values():
        total *= len(lista)
    return total


def expandir(valores: dict[str, list]) -> list[dict]:
    """El producto cartesiano: un `params_mi` completo por combinación."""
    claves = list(valores)
    return [dict(zip(claves, combo)) for combo in product(*(valores[c] for c in claves))]


def _abreviar(clave: str) -> str:
    """`min_cluster_size` → `mcs`."""
    return "".join(palabra[0] for palabra in clave.split("_") if palabra)


def nombrar(grilla: str, combinaciones: list[dict], claves: list[str]) -> tuple[list[str], str | None]:
    """El nombre de cada combinación, que va a la instancia y a la tarea: el de la
    grilla más los hiperparámetros barridos. Devuelve `(nombres, error)`.

    Si con las claves enteras alguno no entra en `name_mi`, se abrevian en todos.
    No se recorta: dos combinaciones podrían quedar con el mismo nombre.
    """
    def armar(etiqueta):
        nombres = []
        for combo in combinaciones:
            detalle = " ".join(f"{etiqueta(c)}={formatear(combo[c])}" for c in claves)
            nombres.append(f"{grilla} · {detalle}" if detalle else grilla)
        return nombres

    nombres = armar(lambda clave: clave)
    if any(len(n) > MAX_NOMBRE for n in nombres):
        nombres = armar(_abreviar)
    largo = max((len(n) for n in nombres), default=0)
    if largo > MAX_NOMBRE:
        return [], (
            f"Los nombres de las instancias llegan a {largo} caracteres y el máximo es "
            f"{MAX_NOMBRE}: acortá el nombre de la grilla o barré menos hiperparámetros."
        )
    return nombres, None


def agrupar(runs: list[dict]) -> dict[str, list[dict]]:
    """Las tareas de cada grilla, en el orden en que vienen (la más nueva primero)."""
    grillas: dict[str, list[dict]] = {}
    for run in runs:
        nombre = (run.get("params_r") or {}).get(CLAVE_GRILLA)
        if nombre:
            grillas.setdefault(nombre, []).append(run)
    return grillas


def slug(nombre: str) -> str:
    """El nombre de la grilla para usar en nombres de archivo y de carpeta."""
    return re.sub(r"[^a-z0-9]+", "-", nombre.lower()).strip("-") or "grilla"


def tar_de_configs(nombre: str) -> str:
    return f"grilla_{slug(nombre)}_configs.tar"


def tar_de_resultados(nombre: str) -> str:
    return f"grilla_{slug(nombre)}.tar"


def carpeta_resultados(nombre: str) -> str:
    """Dónde quedan en la PC los resultados de la grilla, relativo a la carpeta
    local: cada grilla en la suya, para no llenar la de descargas."""
    return slug(nombre)


def comando_extraer(nombre: str, carpeta: str) -> str:
    """Extrae los `.zip` del TAR de resultados en su misma carpeta, para importarlos sueltos."""
    salida = carpeta_resultados(nombre)
    tar = f"{salida}\\{tar_de_resultados(nombre)}"
    return f"tar -xf {_local(carpeta, tar)} -C {_local(carpeta, salida)}"


def id_de_resultado(archivo: str) -> int | None:
    """De qué tarea es un `run_<id>_modelo.zip`. None si el nombre es otro: un
    `run_7_modelo (1).zip` es una descarga repetida y no se adivina cuál vale."""
    coincide = re.fullmatch(r"run_(\d+)_modelo\.zip", archivo)
    return int(coincide.group(1)) if coincide else None


def zips_de_tar(contenido: bytes) -> tuple[list[tuple[str, bytes]], list[str]]:
    """Los `run_<id>_modelo.zip` del TAR de resultados de una grilla, leídos en
    memoria sin extraer nada al disco. Devuelve `(zips, avisos)`: cada zip como
    `(nombre, bytes)`, y lo que se salteó.

    Se mira solo el nombre del archivo, no la carpeta: un TAR armado desde otra
    ruta trae los mismos `.zip` con un prefijo.
    """
    try:
        tf = tarfile.open(fileobj=io.BytesIO(contenido), mode="r:*")
    except tarfile.TarError:
        return [], ["No se pudo leer el archivo como TAR: ¿es el que se bajó del cluster?"]

    zips, avisos, vistos = [], [], set()
    with tf:
        for miembro in tf:
            if miembro.isdir():
                continue
            nombre = miembro.name.replace("\\", "/").rsplit("/", 1)[-1]
            if not miembro.isfile():
                avisos.append(f"`{miembro.name}`: no es un archivo común, se saltea.")
            elif id_de_resultado(nombre) is None:
                avisos.append(f"`{miembro.name}`: el nombre no es `run_<id>_modelo.zip`, se saltea.")
            elif nombre in vistos:
                avisos.append(f"`{miembro.name}`: `{nombre}` está repetido en el TAR, vale el primero.")
            else:
                vistos.add(nombre)
                zips.append((nombre, tf.extractfile(miembro).read()))
    if not zips and not avisos:
        avisos.append("El TAR está vacío.")
    return zips, avisos


def grupos_por_embeddings(ids: list[int], embeddings: dict[int, object]) -> list[list[int]]:
    """Las tareas que usan el mismo modelo de embeddings, de a grupos de dos o más.

    `embeddings` es el valor de `embeddings` en la instancia de cada tarea (`None` si
    el modelo no usa). Como todas comparten corpus y pipeline, las de un grupo
    embeben los mismos textos con el mismo modelo, y en el cluster lo calculan una
    sola vez.
    """
    grupos: dict[str, list[int]] = {}
    for id_r in ids:
        valor = embeddings.get(id_r)
        if valor:
            grupos.setdefault(json.dumps(valor, sort_keys=True), []).append(id_r)
    return [grupo for grupo in grupos.values() if len(grupo) > 1]


def armar_pasos_lote(
    nombre: str, ids: list[int], usuario: str, carpeta: str,
    comparten: list[list[int]] | None = None,
) -> list[Paso]:
    """Los pasos entre bajar los archivos e importar, para toda la grilla junta.
    Supone el preprocesamiento completo: al cluster va solo el modelo.

    Todas las tareas comparten corpus y pipeline, así que el CSV de textos es el
    mismo: se sube el de la primera y en el cluster se enlaza para el resto.

    `comparten` son los grupos de tareas con el mismo modelo de embeddings (ver
    `grupos_por_embeddings`). De cada grupo se lanza primero una, que calcula los
    embeddings, y las demás esperan a que termine bien: lanzadas juntas, escribirían
    a la vez el mismo directorio.
    """
    comparten = comparten or []
    primero, resto = ids[0], ids[1:]
    destino = f"{usuario}@{HOST_SCP}"
    lista = " ".join(str(i) for i in ids)
    comprimido = tar_de_configs(nombre)
    tar = tar_de_resultados(nombre)
    salida = carpeta_resultados(nombre)

    subir = [
        _local(carpeta, f"run_{primero}_textos.csv"),
        _local(carpeta, comprimido),
    ]

    # Un bloque por comando, para copiarlos y correrlos de a uno.
    lanzar = [(
        "Extrae las configuraciones (con `tar`: el login no tiene `unzip`).",
        f"tar -xf ~/{REMOTO_INPUT}{comprimido} -C ~/{REMOTO_INPUT}",
    )]
    if resto:
        lanzar.append((
            "Enlaza el CSV con el nombre de cada tarea, sin copiarlo.",
            f"for id in {' '.join(str(i) for i in resto)}; do "
            f"ln -f ~/{REMOTO_INPUT}run_{primero}_textos.csv ~/{REMOTO_INPUT}run_${{id}}_textos.csv; done",
        ))
    lanzar.append((
        "Revisa que los modelos de HuggingFace de las tareas (el LLM, los embeddings) "
        "estén en el caché: cada uno que falte aparece como `falta <modelo>`, y se lleva "
        "desde tu PC con `scp` (ver \"Los modelos de HuggingFace\" en el README del "
        "cluster); el cluster no los baja.",
        f"for id in {lista}; do bash {PREPARAR_MODELOS} --verificar $id; done",
    ))
    agrupadas = {id_r for grupo in comparten for id_r in grupo}
    sueltas = [i for i in ids if i not in agrupadas]
    if sueltas:
        lanzar.append((
            "Lanza un job de modelo por tarea. Si a alguna le falta algo, lo dice y sigue "
            "con la próxima.",
            f"for id in {' '.join(str(i) for i in sueltas)}; do bash {LANZAR} $id; done",
        ))
    for cabeza, *siguen in comparten:
        lanzar.append((
            f"Lanza la {cabeza}, que calcula los embeddings que comparte con "
            f"{', '.join(str(i) for i in siguen)}, y a esas para que arranquen cuando termine bien.",
            f"bash {LANZAR} {cabeza} && for id in {' '.join(str(i) for i in siguen)}; do "
            f"DEPENDE_DE=$(cat ~/proyect/logs/modelo-{cabeza}.job) bash {LANZAR} $id; done",
        ))

    nota_lanzar = (
        f"Para relanzar una, `bash {LANZAR} <id>` con su id: volver a correr un comando "
        "de los que lanzan manda de nuevo todas sus tareas, también las que ya están en "
        "la cola, y los dos jobs de una misma tarea escriben la misma salida."
        + (
            " Si la primera de un grupo con el mismo modelo de embeddings falla, SLURM "
            "cancela las demás: relanzá la primera y, cuando termine, las otras. Relanzar "
            "una de las otras mientras la primera sigue corriendo la pone a calcular lo "
            "mismo a la vez: en ese caso, "
            f"`DEPENDE_DE=<job de la primera> bash {LANZAR} <id>`."
            if comparten else ""
        )
    )

    return [
        Paso(
            "Subí todo al cluster", EN_PC,
            f"scp -P {PUERTO_SCP} {' '.join(subir)} {destino}:{REMOTO_INPUT}",
            "powershell", "Un solo comando: te pide la contraseña una vez.",
        ),
        Paso("Entrá al cluster", EN_PC, f"ssh {usuario}@{HOST_SSH}", "powershell"),
        Paso(
            "Lanzá toda la grilla", EN_CLUSTER, comandos=lanzar, nota=nota_lanzar,
        ),
        Paso(
            "Mirá cómo va", EN_CLUSTER,
            f'squeue -u {usuario} -o "%.10i %.15j %.3t %.10M %R"',
            nota=(
                "`R` es corriendo y `PD` es en espera. Cuando no aparece ninguna, "
                "terminaron: los logs quedan en `~/proyect/logs`."
            ),
        ),
        Paso(
            "Juntá los resultados", EN_CLUSTER,
            f"tar -cf ~/{REMOTO_OUTPUT}{tar} -C ~/{REMOTO_OUTPUT} "
            + " ".join(f"run_{i}_modelo.zip" for i in ids),
            nota=(
                "Si alguna tarea falló, `tar` avisa que no encuentra su `.zip` y junta "
                "las demás igual."
            ),
        ),
        Paso(
            "Bajalos", EN_PC, lenguaje="powershell",
            comandos=[
                (
                    f"Crea `{salida}`, la carpeta de esta grilla, si no existe.",
                    f"New-Item -ItemType Directory -Force {_local(carpeta, salida)} | Out-Null",
                ),
                (
                    "Baja el TAR con los resultados ahí. Te pide la contraseña.",
                    f"scp -P {PUERTO_SCP} {destino}:{REMOTO_OUTPUT}{tar} {_local(carpeta, salida)}",
                ),
            ],
        ),
    ]
