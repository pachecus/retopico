"""
Componente: grid search de hiperparámetros. Una grilla es un conjunto de tareas
de entrenamiento para el cluster que comparten corpus y pipeline, con una
instancia por cada combinación de valores.

No hay tabla de grillas: las tareas de una misma grilla se reconocen por
`params_r["grilla"]`, que el backend ignora (ver `crud.mensajes_para_run`).

Acá va lo que no dibuja: leer los valores, combinarlos, nombrarlos y armar los
pasos del lote. La página es `pages/Grilla.py`.
"""

import re
from itertools import product

from components.cluster import (
    EN_CLUSTER,
    EN_PC,
    HOST_SCP,
    HOST_SSH,
    LANZAR,
    PUERTO_SCP,
    REMOTO_INPUT,
    REMOTO_OUTPUT,
    Paso,
    _local,
)

CLAVE_GRILLA = "grilla"
# Cada combinación es un job en el cluster y un .zip para importar.
MAX_COMBINACIONES = 50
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
    """Con qué arranca el campo de un hiperparámetro: su default, o `null` si no
    tiene y lo acepta."""
    if "default" in prop:
        return formatear(prop["default"])
    return NULO if tipo_de(prop)[1] else ""


def formatear(valor) -> str:
    """Un valor como se escribe en el campo y se lee en el nombre."""
    if valor is None:
        return NULO
    if isinstance(valor, bool):
        return "true" if valor else "false"
    if isinstance(valor, float):
        return f"{valor:g}"
    return str(valor)


def parsear_valores(texto: str, prop: dict) -> tuple[list, str | None]:
    """Los valores de un hiperparámetro escritos separados por coma. Devuelve
    `(valores, error)`: sin repetidos, en el orden en que se escribieron.

    Un texto vacío es un valor válido (ej. `stopwords_archivo` vacío: ninguna); un
    número vacío, no.
    """
    tipo, acepta_null = tipo_de(prop)
    partes = [p.strip() for p in texto.split(",")]
    if tipo != "string":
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
    """El nombre de la grilla para usar en nombres de archivo."""
    return re.sub(r"[^a-z0-9]+", "-", nombre.lower()).strip("-") or "grilla"


def zip_de_configs(nombre: str) -> str:
    return f"grilla_{slug(nombre)}_configs.zip"


def id_de_resultado(archivo: str) -> int | None:
    """De qué tarea es un `run_<id>_modelo.zip`. None si el nombre es otro: un
    `run_7_modelo (1).zip` es una descarga repetida y no se adivina cuál vale."""
    coincide = re.fullmatch(r"run_(\d+)_modelo\.zip", archivo)
    return int(coincide.group(1)) if coincide else None


def armar_pasos_lote(nombre: str, ids: list[int], usuario: str, carpeta: str) -> list[Paso]:
    """Los pasos entre bajar los archivos e importar, para toda la grilla junta.
    Supone el preprocesamiento completo: al cluster va solo el modelo.

    Todas las tareas comparten corpus y pipeline, así que el CSV de textos es el
    mismo: se sube el de la primera y en el cluster se enlaza para el resto.
    """
    primero, resto = ids[0], ids[1:]
    destino = f"{usuario}@{HOST_SCP}"
    lista = " ".join(str(i) for i in ids)
    comprimido = zip_de_configs(nombre)
    tar = f"grilla_{slug(nombre)}.tar"

    subir = [_local(carpeta, f"run_{primero}_textos.csv")]
    subir += [_local(carpeta, f"run_{i}_config.yaml") for i in ids]

    lanzar = []
    if resto:
        lanzar.append(
            f"for id in {' '.join(str(i) for i in resto)}; do "
            f"ln -f ~/{REMOTO_INPUT}run_{primero}_textos.csv ~/{REMOTO_INPUT}run_${{id}}_textos.csv; done"
        )
    lanzar.append(f"for id in {lista}; do bash {LANZAR} $id; done")

    return [
        Paso(
            "Descomprimí las configuraciones", EN_PC,
            f"tar -xf {_local(carpeta, comprimido)}" + (f" -C {_local(carpeta)}" if carpeta else ""),
            "powershell",
        ),
        Paso(
            "Subí todo al cluster", EN_PC,
            f"scp -P {PUERTO_SCP} {' '.join(subir)} {destino}:{REMOTO_INPUT}",
            "powershell", "Un solo comando: te pide la contraseña una vez.",
        ),
        Paso("Entrá al cluster", EN_PC, f"ssh {usuario}@{HOST_SSH}", "powershell"),
        Paso(
            "Lanzá toda la grilla", EN_CLUSTER, "\n".join(lanzar),
            nota=(
                (
                    "La primera línea enlaza el CSV con el nombre de cada tarea, sin copiarlo. "
                    if resto else ""
                )
                + "Lanza un job de modelo por tarea. Si a alguna le falta algo, lo dice y "
                "sigue con la próxima; relanzar es seguro."
            ),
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
            "Bajalos y descomprimilos", EN_PC,
            f"scp -P {PUERTO_SCP} {destino}:{REMOTO_OUTPUT}{tar} {_local(carpeta)}\n"
            f"tar -xf {_local(carpeta, tar)}" + (f" -C {_local(carpeta)}" if carpeta else ""),
            "powershell", "Te pide la contraseña.",
        ),
    ]
