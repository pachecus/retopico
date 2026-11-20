"""Los CSV para la evaluación humana de los tópicos. Seis subcomandos; los
tres primeros se usan en este orden:

1. `muestra`: sortea N mensajes de un corpus con una semilla. Deja un CSV con
   una sola columna, `id_m`.
2. `palabras`: a partir de ese CSV y unos runs, trae el texto original de cada
   mensaje y el tópico y las palabras que le dio cada run.
3. `metricas`: junta los runs de un mismo modelo con los mismos
   hiperparámetros en los distintos corpus, con su C_V, NPMI, lift,
   diversidad y similitud, y el promedio.
4. `topicos`: los tópicos de unos runs, con nombre, descripción y palabras.
5. `lift`: el lift de cada par (mensaje, run) de un CSV.
6. `metricas_topico`: las métricas guardadas del tópico de cada par.

Las métricas de `metricas` salen de `evaluation.results_ev`: no recalcula
nada. `lift` sí calcula, porque el lift de un mensaje no se guarda. Corre dentro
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

topicos
-------

    python evaluacion_humana.py topicos --runs 413 420

Una fila por tópico, en el orden de `--runs` y, dentro de cada run, en el que
los guardó el modelo: `autor`, `firma`, `modelo`, `corpus` y `run` (como en
`metricas`), `id_dt`, `nombre`, `descripcion` (sólo la escriben los LLM),
`palabras` (las primeras `--top`, por defecto 10, como las dio el modelo),
`mensajes` (cuántos tiene asignados) y `es_outlier` (1 para el grupo sin
tópico, que sale igual para que se vea cuántos mensajes tiene). Los `id_r`
cambian de una base a otra: se sacan de las columnas `run_<corpus>` del CSV
de `metricas` de cada uno, y `firma` sirve para cruzar los archivos.

lift
----

    python evaluacion_humana.py lift --entrada muestras/<muestra>.csv --runs 420 434
    python evaluacion_humana.py lift --entrada muestras/<pedido>.csv

Sólo carga los runs pedidos. Con `--runs`, mide cada mensaje del CSV (basta la
columna `id_m`, como la de `muestra`) en cada uno de esos runs: una fila por
par, por mensaje y en el orden de `--runs`. Sin `--runs`, la entrada tiene
las columnas `id_m` e `id_r`, una fila por par, para cuando cada mensaje va
con runs distintos. Devuelve una fila por par, en ese orden, con `firma`, `topico` (el nombre del tópico
asignado), `es_outlier`, `cobertura` (qué parte de los tokens distintos del
mensaje limpio está entre las top `--top` palabras de su tópico), `base` (la
cobertura media de ese tópico sobre todos los mensajes del run), `lift`
(cobertura / base), `lift_max` y `lift_normalizado`, que son los del método
`assignment_coverage` pero para un solo mensaje: promediados sobre los
mensajes de un tópico dan el lift y el normalizado de ese tópico. `aviso`
explica las filas vacías (run que no existe, mensaje sin tópico o sin texto
limpio en ese run). El grupo sin tópico no es un tema: sus mensajes salen con
cobertura y base, pero sin lift.

La base necesita todos los mensajes del run, así que carga cada run entero
una vez, aunque se pidan pocos mensajes de él.

metricas_topico
---------------

    python evaluacion_humana.py metricas_topico --entrada muestras/<muestra>.csv --runs 420 434

La misma entrada que `lift`. Por cada par (mensaje, run), el tópico que el run
le asignó al mensaje y las métricas de ese tópico tal como están guardadas en
el `per_topic` de cada evaluación, sin recalcular nada: `cv` y `npmi`
(`coherence_cv`, `coherence_npmi`); `lift`, `lift_max`, `lift_normalizado`,
`cobertura`, `base`, `cobertura_cero` y `mejor_en_otro` (`assignment_coverage`,
del tópico, no del mensaje); `palabras_exclusivas` (`topic_diversity`: cuántas
de sus palabras no están en otro tópico) y `similitud` (`topic_similarity`: el
coseno con el tópico que más se le parece). Antes van `id_dt`, `nombre`,
`palabras`, `es_outlier` y `n_mensajes`. El grupo sin tópico sale con las
métricas vacías, y una métrica sin evaluación terminada también: lo avisa al
empezar.
"""

import argparse
import csv
import hashlib
import json
import random
import sys
import time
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
from lib.evaluation import EvaluationInput, build_topic  # noqa: E402
from lib.evaluation.methods.assignment_coverage import message_lifts  # noqa: E402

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
    nombre = nombre_de_archivo(set().union(*autores.values()))
    ruta = Path(args.salida) if args.salida else CARPETA_SALIDA / f"metricas_{nombre}.csv"
    escribir_csv(ruta, columnas, filas)
    return 0


def nombre_de_archivo(autores: set[str]) -> str:
    """El autor que va en el nombre del CSV, para que no se pisen los de los
    tres en el Drive. Si los runs no tienen autor (o hay varios), el del
    .env."""
    autores = set(autores) - {""}
    return (next(iter(autores)) if len(autores) == 1 else None) \
        or crud.local_user_name() or "sin_usuario"


def datos_del_run(session, id_r: int):
    """`(run, fila de configuración)` de un run de modelo, o `(None, motivo)`
    si no existe o no tiene modelo."""
    run = crud.obtener_run(session, id_r)
    if run is None:
        return None, "el run no existe en esta base"
    if run.id_mi is None:
        return None, "el run es de preprocesamiento, no tiene modelo"
    clave = configuracion(run)
    return run, {
        "autor": autor(run),
        "firma": firma(clave),
        "modelo": clave[0],
        "corpus": etiqueta_corpus(run),
    }


# --- 4. topicos ---

def topicos(args) -> int:
    ids_r = list(dict.fromkeys(args.runs))
    with SessionLocal() as session:
        info = {}
        for id_r in ids_r:
            run, datos = datos_del_run(session, id_r)
            if run is None:
                print(f"Aviso: run {id_r}: {datos}")
            else:
                info[id_r] = datos
        filas_db = crud.topicos_de_runs(session, list(info))

    por_run = defaultdict(list)
    for t in filas_db:
        por_run[t.id_r].append(t)

    filas = []
    for id_r in info:
        if not por_run[id_r]:
            print(f"Aviso: run {id_r}: no tiene tópicos guardados")
        for t in por_run[id_r]:
            topico = build_topic(t.name_dt, t.keywords_dt, t.is_outlier_dt)
            filas.append({
                **info[id_r],
                "run": id_r,
                "id_dt": t.id_dt,
                "nombre": t.name_dt,
                "descripcion": t.description_dt,
                "palabras": ", ".join(topico.words[:args.top]),
                "mensajes": t.mensajes,
                "es_outlier": int(topico.is_outlier),
            })
        print(f"Run {id_r}: {len(por_run[id_r])} tópico(s)")

    columnas = ["autor", "firma", "modelo", "corpus", "run", "id_dt", "nombre",
                "descripcion", "palabras", "mensajes", "es_outlier"]
    nombre = nombre_de_archivo({d["autor"] for d in info.values()})
    ruta = Path(args.salida) if args.salida else CARPETA_SALIDA / (
        f"topicos_{nombre}_{'-'.join(map(str, info)) or 'sin_runs'}.csv")
    escribir_csv(ruta, columnas, filas)
    return 0 if info else 1


# --- 5. lift ---

def leer_pares(ruta: Path, ids_r: list[int] | None = None) -> list[tuple[int, int]]:
    """Los pares `(id_m, id_r)` a medir, sin repetidos y en el orden del CSV.

    Con `ids_r`, cada mensaje del CSV con cada uno de esos runs, en ese orden:
    alcanza con la columna `id_m` (la de una muestra) y, si el CSV trae
    `id_r`, se ignora. Sin `ids_r`, los pares salen de las columnas `id_m` e
    `id_r`.
    """
    if ids_r:
        ids_r = list(dict.fromkeys(ids_r))
        return [(id_m, id_r) for id_m in leer_ids(ruta) for id_r in ids_r]
    with ruta.open(encoding="utf-8-sig", newline="") as archivo:
        lector = csv.DictReader(archivo)
        faltan = {"id_m", "id_r"} - set(lector.fieldnames or [])
        if faltan:
            raise SystemExit(f"{ruta} no tiene la(s) columna(s) {', '.join(sorted(faltan))}"
                             " (con sólo id_m, pasá los runs con --runs)")
        pares = [(int(fila["id_m"]), int(fila["id_r"])) for fila in lector
                 if (fila["id_m"] or "").strip() and (fila["id_r"] or "").strip()]
    return list(dict.fromkeys(pares))


def entrada_del_run(session, run) -> EvaluationInput:
    """Lo mismo que carga el orquestador para `assignment_coverage`: tópicos,
    asignaciones y textos limpios con el pipeline del run."""
    return EvaluationInput(
        id_r=run.id_r,
        topics={t.id_dt: build_topic(t.name_dt, t.keywords_dt, t.is_outlier_dt)
                for t in crud.topics_of_run(session, run.id_r)},
        assignments=crud.topic_assignments(session, run.id_r),
        texts={r.id_m: r.clean_message_mv
               for r in crud.mensajes_limpios_para_run(session, run).all()},
    )


def motivo_sin_lift(data: EvaluationInput, id_m: int) -> str:
    """Por qué un mensaje pedido no quedó en la cuenta del lift."""
    if id_m not in data.assignments:
        return "el run no le asignó tópico (o no está en su corpus)"
    if not (data.texts.get(id_m) or "").split():
        return "no tiene texto limpio en el pipeline del run"
    return "su tópico no está entre los del run"


def lift(args) -> int:
    entrada = Path(args.entrada)
    pares = leer_pares(entrada, args.runs)
    pedidos = defaultdict(set)
    for id_m, id_r in pares:
        pedidos[id_r].add(id_m)
    print(f"{len(pares)} par(es) en {len(pedidos)} run(s)")

    # {(id_m, id_r): fila}, y lo común a cada run.
    resultados: dict[tuple[int, int], dict] = {}
    por_run: dict[int, dict] = {}
    autores = set()
    for id_r, ids_m in pedidos.items():
        inicio = time.monotonic()
        with SessionLocal() as session:
            run, datos = datos_del_run(session, id_r)
            if run is None:
                por_run[id_r] = {"aviso": datos}
                print(f"Aviso: run {id_r}: {datos}")
                continue
            data = entrada_del_run(session, run)
        autores.add(datos["autor"])
        por_run[id_r] = {"firma": datos["firma"]}
        try:
            lifts = message_lifts(data, args.top, ids_m)
        except ValueError as e:
            por_run[id_r]["aviso"] = str(e)
            print(f"Aviso: run {id_r}: {e}")
            continue
        for id_m in ids_m:
            valores = lifts.get(id_m)
            if valores is None:
                resultados[(id_m, id_r)] = {"aviso": motivo_sin_lift(data, id_m)}
                continue
            resultados[(id_m, id_r)] = {
                "topico": data.topics[valores["id_dt"]].name,
                "es_outlier": int(valores["is_outlier"]),
                "cobertura": valores["coverage"],
                "base": valores["baseline"],
                "lift": valores["lift"],
                "lift_max": valores["lift_max"],
                "lift_normalizado": valores["lift_normalized"],
                "aviso": "grupo sin tópico: no es un tema, no tiene lift"
                         if valores["is_outlier"] else None,
            }
        print(f"Run {id_r}: {len(lifts)} de {len(ids_m)} mensaje(s) con lift"
              f" · {len(data.assignments)} mensaje(s) en el run"
              f" · {time.monotonic() - inicio:.1f} s")

    filas = [{"id_m": id_m, "id_r": id_r, **por_run[id_r], **resultados.get((id_m, id_r), {})}
             for id_m, id_r in pares]
    columnas = ["id_m", "id_r", "firma", "topico", "es_outlier", "cobertura", "base",
                "lift", "lift_max", "lift_normalizado", "aviso"]
    runs = f"_{'-'.join(map(str, dict.fromkeys(args.runs)))}" if args.runs else ""
    ruta = Path(args.salida) if args.salida else entrada.with_name(
        f"{entrada.stem}_lift{runs}_{nombre_de_archivo(autores)}.csv")
    escribir_csv(ruta, columnas, filas)
    return 0


# --- 6. metricas_topico ---

# Columna del CSV -> (método, campo de `per_topic`). Todo lo guardado en
# `evaluation.results_ev`: no se recalcula nada.
METRICAS_TOPICO = {
    "cv": ("coherence_cv", "value"),
    "npmi": ("coherence_npmi", "value"),
    "lift": ("assignment_coverage", "lift"),
    "lift_max": ("assignment_coverage", "lift_max"),
    "lift_normalizado": ("assignment_coverage", "lift_normalized"),
    "cobertura": ("assignment_coverage", "coverage"),
    "base": ("assignment_coverage", "baseline"),
    "cobertura_cero": ("assignment_coverage", "zero_coverage"),
    "mejor_en_otro": ("assignment_coverage", "better_elsewhere"),
    "palabras_exclusivas": ("topic_diversity", "exclusive_words"),
    "similitud": ("topic_similarity", "value"),
}


def metricas_topico(args) -> int:
    entrada = Path(args.entrada)
    pares = leer_pares(entrada, args.runs)
    ids_r = list(dict.fromkeys(id_r for _, id_r in pares))
    ids_m = list(dict.fromkeys(id_m for id_m, _ in pares))
    print(f"{len(pares)} par(es) en {len(ids_r)} run(s)")

    metodos = sorted({metodo for metodo, _ in METRICAS_TOPICO.values()})
    with SessionLocal() as session:
        por_run, autores = {}, set()
        for id_r in ids_r:
            run, datos = datos_del_run(session, id_r)
            if run is None:
                por_run[id_r] = {"aviso": datos}
                print(f"Aviso: run {id_r}: {datos}")
            else:
                por_run[id_r] = {k: datos[k] for k in ("firma", "modelo", "corpus")}
                autores.add(datos["autor"])
        validos = [id_r for id_r in ids_r if "aviso" not in por_run[id_r]]
        asignados = {(t.id_r, t.id_m): t.id_dt
                     for t in crud.topicos_de_mensajes_en_runs(session, validos, ids_m)}
        topicos_db = {t.id_dt: t for t in crud.topicos_de_runs(session, validos)}
        resultados = crud.resultados_de_evaluaciones(session, validos, metodos)

    for id_r in validos:
        faltan = [m for m in metodos if (id_r, m) not in resultados]
        if faltan:
            print(f"Aviso: run {id_r}: sin evaluación terminada de {', '.join(faltan)}")

    filas = []
    for id_m, id_r in pares:
        fila = {"id_m": id_m, "id_r": id_r, **por_run[id_r]}
        id_dt = asignados.get((id_r, id_m))
        if "aviso" in fila:
            pass
        elif id_dt is None:
            fila["aviso"] = "el run no le asignó tópico (o no está en su corpus)"
        else:
            t = topicos_db[id_dt]
            topico = build_topic(t.name_dt, t.keywords_dt, t.is_outlier_dt)
            fila.update({
                "id_dt": id_dt,
                "nombre": t.name_dt,
                "palabras": ", ".join(topico.words[:args.top]),
                "es_outlier": int(topico.is_outlier),
                "n_mensajes": t.mensajes,
            })
            if topico.is_outlier:
                # El grupo sin tópico no es un tema: sus números están en
                # `per_topic`, pero no son métricas de un tópico.
                fila["aviso"] = "grupo sin tópico: no es un tema, sin métricas"
            else:
                for nombre, (metodo, campo) in METRICAS_TOPICO.items():
                    per_topic = (resultados.get((id_r, metodo)) or {}).get("per_topic") or {}
                    fila[nombre] = (per_topic.get(str(id_dt)) or {}).get(campo)
        filas.append(fila)

    con_topico = sum(1 for f in filas if f.get("id_dt") is not None)
    print(f"{con_topico} de {len(filas)} par(es) con tópico")
    columnas = ["id_m", "id_r", "firma", "modelo", "corpus", "id_dt", "nombre", "palabras",
                "es_outlier", "n_mensajes", *METRICAS_TOPICO, "aviso"]
    runs = f"_{'-'.join(map(str, ids_r))}" if args.runs else ""
    ruta = Path(args.salida) if args.salida else entrada.with_name(
        f"{entrada.stem}_metricas_topico{runs}_{nombre_de_archivo(autores)}.csv")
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

    p = sub.add_parser("topicos", help="nombre, descripción y palabras de los tópicos")
    p.add_argument("--runs", type=int, nargs="+", required=True, help="id_r de los runs")
    p.add_argument("--top", type=int, default=10, help="palabras clave por tópico (10)")
    p.add_argument("--salida", help="ruta del CSV")
    p.set_defaults(funcion=topicos)

    p = sub.add_parser("lift", help="lift de cada par (mensaje, run) de un CSV")
    p.add_argument("--entrada", required=True,
                   help="CSV con id_m e id_r, o sólo id_m si se pasa --runs")
    p.add_argument("--runs", type=int, nargs="+",
                   help="id_r de los runs: mide cada mensaje del CSV en cada uno")
    p.add_argument("--top", type=int, default=10,
                   help="palabras del tópico que cuentan (10, como la evaluación)")
    p.add_argument("--salida", help="ruta del CSV")
    p.set_defaults(funcion=lift)

    p = sub.add_parser("metricas_topico",
                       help="métricas guardadas del tópico de cada par (mensaje, run)")
    p.add_argument("--entrada", required=True,
                   help="CSV con id_m e id_r, o sólo id_m si se pasa --runs")
    p.add_argument("--runs", type=int, nargs="+",
                   help="id_r de los runs: cada mensaje del CSV en cada uno")
    p.add_argument("--top", type=int, default=10, help="palabras clave por tópico (10)")
    p.add_argument("--salida", help="ruta del CSV")
    p.set_defaults(funcion=metricas_topico)

    args = parser.parse_args()
    if getattr(args, "n", 1) <= 0:
        parser.error("--n tiene que ser mayor que 0")
    return args.funcion(args)


if __name__ == "__main__":
    sys.exit(main())
