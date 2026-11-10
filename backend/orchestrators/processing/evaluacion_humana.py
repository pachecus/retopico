"""Los CSV para la evaluación humana de los tópicos. Tres subcomandos, que se
usan en este orden:

1. `muestra`: sortea N mensajes de un corpus con una semilla. Deja un CSV con
   una sola columna, `id_m`.
2. `palabras`: a partir de ese CSV y unos runs, trae el texto original de cada
   mensaje y el tópico y las palabras que le dio cada run.
3. `metricas`: junta los runs de un mismo modelo con los mismos
   hiperparámetros en los distintos corpus, con su C_V, NPMI, lift,
   diversidad y similitud, y el promedio.

No recalcula nada: las métricas salen de `evaluation.results_ev`. Corre dentro
del contenedor del orquestador de procesamiento, que ya tiene `lib/` y la
conexión a la base:

    docker compose exec processing_orchestrator python evaluacion_humana.py <subcomando> ...

Los CSV quedan por defecto en `muestras/`, al lado del script (en la máquina,
`backend/orchestrators/processing/muestras/`, fuera de git porque llevan
texto de mensajes). Se escriben en UTF-8 con BOM, para que Excel y Google
Sheets abran bien las tildes. `--salida` elige otra ruta.

muestra
-------

    python evaluacion_humana.py muestra --snapshot 13 \\
        --desde 2020-03-16 --hasta 2020-03-22 --semilla 42 --n 50

El corpus es el mismo que ve un run con ese snapshot, esas fechas y esos
idiomas (`--idiomas`, por defecto `es`), sobre los mensajes crudos: no
importa si están preprocesados. Los ids quedan en el orden del sorteo, así que
los primeros 20 de una muestra de 50 son los mismos que una de 20 con la
misma semilla. Con el mismo corpus importado en las tres bases, la misma
semilla da los mismos ids en todas.

palabras
--------

    python evaluacion_humana.py palabras --entrada muestras/<muestra>.csv \\
        --runs 52 413

Una fila por mensaje, en el orden del CSV de entrada: `id_m`, `mensaje` (el
texto original, sin preprocesar) y, por cada run, `topico_<id_r>` y
`palabras_<id_r>` (las primeras `--top` palabras clave, por defecto 10, como
las dio el modelo: pueden ser frases). Si el run no le asignó tópico al
mensaje, las dos quedan vacías.

metricas
--------

    python evaluacion_humana.py metricas \\
        --corpus 2020-03-16:2020-03-22 2022-11-28:2022-12-04 2024-10-28:2024-11-03

Cada run de entrenamiento crea su propia instancia, así que lo que junta los
runs de una misma configuración en distintos corpus no es `id_mi` sino el
**modelo, el pipeline y los hiperparámetros** (`params_mi`, comparado con las
claves ordenadas). Una fila por configuración:

- `autor`, `firma`, `modelo`, `pipeline`, `hiperparametros`. `firma` es un
  hash corto de modelo, pipeline e hiperparámetros: es igual en todas las
  bases, así que sirve para cruzar las filas de los tres aunque los `id_r` se
  repitan. `autor` es el de los runs o, si no tienen, el `USUARIO` del .env.
- Por cada corpus (`desde_hasta`): `run`, `cv`, `npmi`, `lift`,
  `lift_normalizado`, `diversidad` (`topic_diversity`) y `similitud`
  (`topic_similarity`, el promedio de todos los pares: baja = los tópicos no
  se pisan), del valor global de cada evaluación. Además `topicos` (sin el
  grupo sin tópico, de `topic_diversity`), `outliers` (mensajes en el grupo
  sin tópico) y `outliers_pct` (qué parte de los mensajes del run son), de
  `assignment_coverage`.
- `promedio_<métrica>` de cada una, sobre los corpus que tienen run, y
  `corpus_con_run`, cuántos son.

`--corpus` elige los corpus y su orden (por defecto, todos los que tengan
runs). `--modelo` deja sólo esos modelos (`name_mdl`). Si una configuración
tiene más de un run en el mismo corpus, usa el más nuevo y avisa.
"""

import argparse
import csv
import hashlib
import json
import random
import sys
from collections import defaultdict
from datetime import date
from pathlib import Path

# En el contenedor `lib/` está al lado del script (/app/lib). En el repo está
# dos carpetas arriba (backend/lib).
_CARPETA = Path(__file__).resolve().parent
if not (_CARPETA / "lib").is_dir():
    sys.path.insert(0, str(_CARPETA.parents[1]))
from lib.db_manager import crud  # noqa: E402
from lib.db_manager.database import SessionLocal  # noqa: E402
from lib.evaluation import build_topic  # noqa: E402

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

CARPETA_SALIDA = _CARPETA / "muestras"

# Métrica del CSV -> (método, campo de `global`).
METRICAS = {
    "cv": ("coherence_cv", "value"),
    "npmi": ("coherence_npmi", "value"),
    "lift": ("assignment_coverage", "value"),
    "lift_normalizado": ("assignment_coverage", "lift_normalized"),
    "diversidad": ("topic_diversity", "value"),
    "similitud": ("topic_similarity", "value"),
    # Tópicos de verdad: sin el grupo sin tópico.
    "topicos": ("topic_diversity", "topics"),
    # Mensajes en el grupo sin tópico, y qué parte son de los del run.
    "outliers": ("assignment_coverage", "messages_outlier"),
    "outliers_pct": ("assignment_coverage", lambda g: (
        round(g["messages_outlier"] / (g["messages"] + g["messages_outlier"]), 4)
        if g.get("messages_outlier") is not None and g.get("messages") is not None
        and g["messages"] + g["messages_outlier"] > 0 else None)),
}
METODOS = sorted({metodo for metodo, _ in METRICAS.values()})


# --- Comunes ---

def fecha(texto: str) -> date:
    return date.fromisoformat(texto)


def escribir_csv(ruta: Path, columnas: list[str], filas: list[dict]) -> None:
    ruta.parent.mkdir(parents=True, exist_ok=True)
    with ruta.open("w", encoding="utf-8-sig", newline="") as archivo:
        escritor = csv.DictWriter(archivo, fieldnames=columnas)
        escritor.writeheader()
        for fila in filas:
            escritor.writerow({k: "" if v is None else v for k, v in fila.items()})
    print(f"{len(filas)} fila(s) en {ruta}")


# --- 1. muestra ---

def muestra(args) -> int:
    with SessionLocal() as session:
        ids = crud.ids_de_corpus(session, id_ss=args.snapshot, fecha_inicio=args.desde,
                                 fecha_fin=args.hasta, idiomas=args.idiomas)
    print(f"Corpus: snapshot {args.snapshot} · {args.desde} a {args.hasta}"
          f" · idiomas {', '.join(args.idiomas)} · {len(ids)} mensaje(s)")
    if args.n > len(ids):
        print(f"No alcanzan los mensajes: se pidieron {args.n}.")
        return 1

    # `ids` viene ordenado por id_m, así que la semilla basta para repetirla.
    sorteados = random.Random(args.semilla).sample(ids, args.n)
    ruta = Path(args.salida) if args.salida else CARPETA_SALIDA / (
        f"muestra_ss{args.snapshot}_{args.desde}_{args.hasta}"
        f"_semilla{args.semilla}_n{args.n}.csv")
    escribir_csv(ruta, ["id_m"], [{"id_m": id_m} for id_m in sorteados])
    return 0


# --- 2. palabras ---

def leer_ids(ruta: Path) -> list[int]:
    with ruta.open(encoding="utf-8-sig", newline="") as archivo:
        lector = csv.DictReader(archivo)
        if "id_m" not in (lector.fieldnames or []):
            raise SystemExit(f"{ruta} no tiene la columna id_m")
        ids = [int(fila["id_m"]) for fila in lector if (fila["id_m"] or "").strip()]
    # Sin repetidos, en el orden del archivo.
    return list(dict.fromkeys(ids))


def palabras(args) -> int:
    entrada = Path(args.entrada)
    ids_m = leer_ids(entrada)
    ids_r = list(dict.fromkeys(args.runs))

    with SessionLocal() as session:
        textos = crud.textos_de_mensajes(session, ids_m)
        asignados = {(t.id_r, t.id_m): t
                     for t in crud.topicos_de_mensajes_en_runs(session, ids_r, ids_m)}

    faltan = [id_m for id_m in ids_m if id_m not in textos]
    if faltan:
        print(f"Aviso: {len(faltan)} id(s) no están en la base: {faltan[:10]}")
    for id_r in ids_r:
        cuantos = sum((id_r, id_m) in asignados for id_m in ids_m)
        print(f"Run {id_r}: {cuantos} de {len(ids_m)} mensaje(s) con tópico")

    filas = []
    for id_m in ids_m:
        fila = {"id_m": id_m, "mensaje": textos.get(id_m)}
        for id_r in ids_r:
            asignado = asignados.get((id_r, id_m))
            if asignado is None:
                continue
            topico = build_topic(asignado.name_dt, asignado.keywords_dt,
                                 asignado.is_outlier_dt)
            fila[f"topico_{id_r}"] = asignado.name_dt
            fila[f"palabras_{id_r}"] = ", ".join(topico.words[:args.top])
        filas.append(fila)

    columnas = ["id_m", "mensaje"]
    for id_r in ids_r:
        columnas += [f"topico_{id_r}", f"palabras_{id_r}"]
    ruta = Path(args.salida) if args.salida else entrada.with_name(
        f"{entrada.stem}_palabras_{'-'.join(map(str, ids_r))}.csv")
    escribir_csv(ruta, columnas, filas)
    return 0


# --- 3. metricas ---

def etiqueta_corpus(run) -> str:
    params = run.params_r or {}
    return f"{params.get('fecha_inicio')}_{params.get('fecha_fin')}"


def configuracion(run) -> tuple[str, str, str]:
    """(modelo, pipeline, hiperparámetros como JSON con las claves ordenadas):
    lo que tienen en común los runs de una misma configuración en distintos
    corpus, y en distintas bases."""
    instancia = run.model_instance_1
    return (
        instancia.model_1.name_mdl,
        run.preprocessing_pipeline_1.name_pp,
        json.dumps(instancia.params_mi or {}, sort_keys=True, ensure_ascii=False),
    )


def firma(clave: tuple[str, str, str]) -> str:
    return hashlib.sha1(json.dumps(clave, ensure_ascii=False).encode("utf-8")).hexdigest()[:10]


def autor(run) -> str:
    return run.user_1.name_u if run.user_1 else (crud.local_user_name() or "")


def valor_global(resultados: dict, id_r: int, metodo: str, campo):
    """Un campo del `global` de una evaluación, o lo que calcule `campo` a
    partir de ese `global` si es una función."""
    glob = (resultados.get((id_r, metodo)) or {}).get("global") or {}
    return campo(glob) if callable(campo) else glob.get(campo)


def promedio(valores: list) -> float | None:
    valores = [v for v in valores if v is not None]
    return round(sum(valores) / len(valores), 4) if valores else None


def metricas(args) -> int:
    pedidos = None
    if args.corpus:
        pedidos = []
        for texto in args.corpus:
            desde, _, hasta = texto.partition(":")
            pedidos.append(f"{fecha(desde)}_{fecha(hasta or desde)}")

    with SessionLocal() as session:
        runs = crud.runs_de_modelo_terminados(session)
        if args.modelo:
            modelos = {m.lower() for m in args.modelo}
            runs = [r for r in runs if r.model_instance_1.model_1.name_mdl.lower() in modelos]
        if pedidos is not None:
            runs = [r for r in runs if etiqueta_corpus(r) in pedidos]
        # Se arma todo adentro de la sesión: las relaciones de los runs se leen
        # recién acá.
        grupos: dict[tuple, dict[str, list]] = defaultdict(lambda: defaultdict(list))
        autores: dict[tuple, set] = defaultdict(set)
        for run in runs:
            clave = configuracion(run)
            grupos[clave][etiqueta_corpus(run)].append(run.id_r)
            autores[clave].add(autor(run))
        resultados = crud.resultados_de_evaluaciones(session, [r.id_r for r in runs], METODOS)

    corpus = pedidos or sorted({etiqueta_corpus(r) for r in runs})
    print(f"Runs: {len(runs)} · configuraciones: {len(grupos)} · corpus: {', '.join(corpus)}")

    filas, avisos = [], []
    for clave, por_corpus in sorted(grupos.items()):
        modelo, pipeline, hiperparametros = clave
        fila = {
            "autor": ", ".join(sorted(autores[clave])),
            "firma": firma(clave),
            "modelo": modelo,
            "pipeline": pipeline,
            "hiperparametros": hiperparametros,
        }
        por_metrica = defaultdict(list)
        for etiqueta in corpus:
            ids = sorted(por_corpus.get(etiqueta, []))
            if not ids:
                continue
            if len(ids) > 1:
                avisos.append(f"{modelo} {fila['firma']}: {len(ids)} runs en {etiqueta} "
                              f"({', '.join(map(str, ids))}); se usa el {ids[-1]}")
            id_r = ids[-1]
            fila[f"run_{etiqueta}"] = id_r
            for nombre, (metodo, campo) in METRICAS.items():
                valor = valor_global(resultados, id_r, metodo, campo)
                if valor is None:
                    avisos.append(f"run {id_r} sin {metodo} terminado")
                fila[f"{nombre}_{etiqueta}"] = valor
                por_metrica[nombre].append(valor)
        fila["corpus_con_run"] = sum(1 for e in corpus if por_corpus.get(e))
        for nombre in METRICAS:
            fila[f"promedio_{nombre}"] = promedio(por_metrica[nombre])
        filas.append(fila)

    columnas = ["autor", "firma", "modelo", "pipeline", "hiperparametros"]
    for etiqueta in corpus:
        columnas += [f"run_{etiqueta}"] + [f"{nombre}_{etiqueta}" for nombre in METRICAS]
    columnas += ["corpus_con_run"] + [f"promedio_{nombre}" for nombre in METRICAS]

    for aviso in dict.fromkeys(avisos):
        print(f"Aviso: {aviso}")
    incompletas = sum(1 for f in filas if f["corpus_con_run"] < len(corpus))
    if incompletas:
        print(f"{incompletas} configuración(es) no tienen run en todos los corpus.")
    # El archivo lleva el nombre del autor para que no se pisen los de los tres
    # en el Drive. Si los runs no tienen autor (o hay varios), el del .env.
    todos = set().union(*autores.values()) - {""}
    nombre_autor = (next(iter(todos)) if len(todos) == 1 else None) \
        or crud.local_user_name() or "sin_usuario"
    ruta = Path(args.salida) if args.salida else CARPETA_SALIDA / f"metricas_{nombre_autor}.csv"
    escribir_csv(ruta, columnas, filas)
    return 0


# --- Línea de comandos ---

def main() -> int:
    parser = argparse.ArgumentParser(description="CSV para la evaluación humana de tópicos.")
    sub = parser.add_subparsers(dest="comando", required=True)

    p = sub.add_parser("muestra", help="sortea N mensajes de un corpus con una semilla")
    p.add_argument("--snapshot", type=int, required=True, help="id_ss del corpus")
    p.add_argument("--desde", type=fecha, required=True, help="fecha_inicio (AAAA-MM-DD)")
    p.add_argument("--hasta", type=fecha, required=True, help="fecha_fin (AAAA-MM-DD)")
    p.add_argument("--idiomas", nargs="+", default=["es"], help="idiomas (por defecto es)")
    p.add_argument("--semilla", type=int, required=True)
    p.add_argument("--n", type=int, required=True, help="cantidad de mensajes")
    p.add_argument("--salida", help="ruta del CSV")
    p.set_defaults(funcion=muestra)

    p = sub.add_parser("palabras", help="texto original y palabras clave de cada run")
    p.add_argument("--entrada", required=True, help="CSV con la columna id_m")
    p.add_argument("--runs", type=int, nargs="+", required=True, help="id_r de los runs")
    p.add_argument("--top", type=int, default=10, help="palabras clave por tópico (10)")
    p.add_argument("--salida", help="ruta del CSV")
    p.set_defaults(funcion=palabras)

    p = sub.add_parser("metricas", help="métricas por configuración en cada corpus")
    p.add_argument("--corpus", nargs="+", help="corpus como desde:hasta (AAAA-MM-DD)")
    p.add_argument("--modelo", nargs="+", help="sólo estos modelos (name_mdl)")
    p.add_argument("--salida", help="ruta del CSV")
    p.set_defaults(funcion=metricas)

    args = parser.parse_args()
    if getattr(args, "n", 1) <= 0:
        parser.error("--n tiene que ser mayor que 0")
    return args.funcion(args)


if __name__ == "__main__":
    sys.exit(main())
