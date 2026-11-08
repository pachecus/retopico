"""Arma un CSV con una muestra al azar de mensajes de un corpus para evaluación
humana: a qué tópico mandó cada run a cada mensaje y las métricas ya guardadas
de ese tópico.

Un **corpus** es lo que comparten los runs comparables: el snapshot, la
ventana de fechas, los idiomas y los foros de `params_r`. El pipeline no es
parte del corpus, así se pueden comparar sobre los mismos mensajes un modelo
de bolsa de palabras y un LLM. Si hace falta, se filtra con `--pipeline`.

No recalcula nada: C_V, NPMI y lift salen de `evaluation.results_ev`
(`per_topic`), y la cobertura de cada mensaje se cuenta acá sobre los N de la
muestra, con el mismo criterio que `assignment_coverage`.

Corre dentro del contenedor del orquestador de procesamiento, que ya tiene
`lib/` y la conexión a la base. Sin parámetros lista los corpus disponibles,
cuántos runs tiene cada uno y el comando para sacar una muestra:

    docker compose exec processing_orchestrator python muestra_evaluacion_humana.py

Parámetros:

--snapshot ID --desde AAAA-MM-DD --hasta AAAA-MM-DD
    El corpus: `id_ss` y la ventana de fechas de `params_r`. Con eso solo,
    dice cuántos runs coinciden y cuántos mensajes tienen tópico en todos
    ellos, sin escribir nada.

--idiomas es [en ...]
    Los idiomas de `params_r`. Por defecto `es`.

--pipeline ID [ID ...]
    Sólo los runs de esos pipelines (`id_pp`).

--modelo NOMBRE [NOMBRE ...]
    Sólo los runs de esos modelos (`name_mdl`, sin distinguir mayúsculas).

--runs ID [ID ...]
    Sólo estos runs, dentro de los del corpus.

--semilla S --n N
    Saca N mensajes al azar, con esa semilla, de los que tienen tópico en
    todos los runs que quedaron. La misma semilla con los mismos runs da
    siempre la misma muestra.

--salida RUTA
    Dónde escribir el CSV. Por defecto en `muestras/`, al lado del script,
    que en la máquina es `backend/orchestrators/processing/muestras/`.

Ejemplo:

    docker compose exec processing_orchestrator python muestra_evaluacion_humana.py \\
        --snapshot 13 --desde 2020-03-16 --hasta 2020-03-22 --semilla 42 --n 50

El CSV tiene una fila por mensaje y run, ordenado por mensaje. Lleva BOM
(UTF-8) para que Excel abra bien las tildes. Columnas:

- `muestra`, `id_m`, `red`, `foro`, `hilo`, `fecha`, `mensaje`: el mensaje,
  con su texto original sin preprocesar.
- `id_r`, `modelo`, `instancia`, `grilla`, `id_pp`: el run.
- `id_dt`, `topico`, `descripcion`, `palabras`, `es_outlier`, `probabilidad`:
  el tópico que le dio ese run y la probabilidad de la asignación.
- `cv`, `npmi`, `npmi_ponderada`, `lift`, `lift_normalizado`: del tópico, tal
  como están en `per_topic`. Vacías si el run no tiene esa evaluación
  terminada o el tópico no se pudo medir.
- `cobertura_mensaje`: qué parte de las palabras del mensaje limpio está en el
  top 10 de su tópico.
- `lift_mensaje`: esa cobertura dividida por la `baseline` del tópico (la
  cobertura media que tendría con un mensaje al azar). 1 = igual que el azar.
  La `baseline` está guardada con 4 decimales, así que el valor puede diferir
  un poco de uno recalculado de cero.

C_V y NPMI no existen por mensaje: miden si las palabras del tópico aparecen
juntas en todo el corpus.
"""

import argparse
import csv
import random
import sys
from collections import defaultdict
from datetime import date
from pathlib import Path

# `lib/` está dos carpetas arriba en el repo (backend/lib) y al lado en el
# contenedor (/app/lib, que ya está en el path por ser la carpeta del script).
_RAIZ = Path(__file__).resolve().parent
if not (_RAIZ / "lib").is_dir():
    sys.path.insert(0, str(_RAIZ.parents[1]))
from lib.db_manager import crud  # noqa: E402
from lib.db_manager.database import SessionLocal  # noqa: E402
from lib.evaluation import build_topic  # noqa: E402
from lib.evaluation.input import tokenize  # noqa: E402

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

CARPETA_SALIDA = Path(__file__).resolve().parent / "muestras"

# Métrica del CSV -> (método, campo de `per_topic`).
METRICAS = {
    "cv": ("coherence_cv", "value"),
    "npmi": ("coherence_npmi", "value"),
    "npmi_ponderada": ("coherence_npmi_weighted", "value"),
    "lift": ("assignment_coverage", "lift"),
    "lift_normalizado": ("assignment_coverage", "lift_normalized"),
}
METODOS = sorted({metodo for metodo, _ in METRICAS.values()})
TOP_N_POR_DEFECTO = 10

COLUMNAS = [
    "muestra", "id_m", "red", "foro", "hilo", "fecha", "mensaje",
    "id_r", "modelo", "instancia", "grilla", "id_pp",
    "id_dt", "topico", "descripcion", "palabras", "es_outlier", "probabilidad",
    *METRICAS, "cobertura_mensaje", "lift_mensaje",
]


# --- Corpus ---

def clave_corpus(run) -> tuple:
    """Lo que tienen que compartir dos runs para estar sobre el mismo corpus."""
    params = run.params_r or {}
    foros = params.get("foros")
    return (
        run.id_ss,
        params.get("fecha_inicio"),
        params.get("fecha_fin"),
        tuple(sorted(params.get("idiomas") or [])),
        tuple(sorted(foros)) if foros else None,
    )


def nombre_modelo(run) -> str:
    instancia = run.model_instance_1
    return instancia.model_1.name_mdl if instancia and instancia.model_1 else "—"


def runs_de_modelo(session) -> list:
    """Los runs de modelo terminados, del más viejo al más nuevo."""
    runs = [r for r in crud.listar_runs(session)
            if r.id_mi is not None and r.status_r == "FINISHED"]
    return sorted(runs, key=lambda r: r.id_r)


def listar_corpus(runs: list) -> None:
    por_corpus = defaultdict(list)
    for run in runs:
        por_corpus[clave_corpus(run)].append(run)

    print(f"Corpus con runs de modelo terminados: {len(por_corpus)}\n")
    for (id_ss, desde, hasta, idiomas, foros), grupo in sorted(
            por_corpus.items(), key=lambda item: tuple(str(x) for x in item[0])):
        print(f"Snapshot {id_ss} · {desde} a {hasta} · idiomas {', '.join(idiomas) or 'todos'}"
              f" · foros {'todos' if foros is None else len(foros)} · {len(grupo)} run(s)")
        por_pipeline = defaultdict(lambda: defaultdict(int))
        for run in grupo:
            por_pipeline[run.id_pp][nombre_modelo(run)] += 1
        for id_pp, modelos in sorted(por_pipeline.items()):
            detalle = ", ".join(f"{m} {c}" for m, c in sorted(modelos.items()))
            print(f"    pipeline {id_pp}: {detalle}")
        comando = f"--snapshot {id_ss} --desde {desde} --hasta {hasta}"
        if idiomas and idiomas != ("es",):
            comando += f" --idiomas {' '.join(idiomas)}"
        print(f"    {comando}")
        if foros is not None:
            print("    (filtra por foros: este script todavía no elige corpus con foros)")
        print()
    print("Agregá --semilla y --n a uno de esos comandos para sacar la muestra.")


def elegir_runs(runs: list, args) -> list:
    """Los runs del corpus pedido, con los filtros de la línea de comandos."""
    clave = (args.snapshot, args.desde, args.hasta, tuple(sorted(args.idiomas)), None)
    elegidos = [r for r in runs if clave_corpus(r) == clave]
    if args.pipeline:
        elegidos = [r for r in elegidos if r.id_pp in args.pipeline]
    if args.modelo:
        pedidos = {m.lower() for m in args.modelo}
        elegidos = [r for r in elegidos if nombre_modelo(r).lower() in pedidos]
    if args.runs:
        elegidos = [r for r in elegidos if r.id_r in args.runs]
    return elegidos


# --- Métricas ---

def valor_de_topico(resultados: dict, id_r: int, metodo: str, campo: str, id_dt: int):
    """El campo de `per_topic` de ese tópico, o None si no está."""
    resultado = resultados.get((id_r, metodo)) or {}
    return ((resultado.get("per_topic") or {}).get(str(id_dt)) or {}).get(campo)


def top_n_de_cobertura(resultados: dict, id_r: int) -> int:
    resultado = resultados.get((id_r, "assignment_coverage")) or {}
    return (resultado.get("params") or {}).get("top_n", TOP_N_POR_DEFECTO)


def cobertura_y_lift(texto: str | None, top: list[str], baseline):
    """La cobertura del mensaje por las palabras de su tópico y su lift, con
    el criterio de `assignment_coverage`: tokens únicos del texto limpio, y
    base 0 es el azar (lift 1)."""
    tokens = set(tokenize(texto))
    if not tokens:
        return None, None
    cobertura = len(tokens & set(top)) / len(tokens)
    if baseline is None:
        return round(cobertura, 4), None
    lift = cobertura / baseline if baseline > 0 else 1.0
    return round(cobertura, 4), round(lift, 4)


# --- Muestra ---

def ruta_por_defecto(args) -> Path:
    nombre = (f"muestra_ss{args.snapshot}_{args.desde}_{args.hasta}"
              f"_semilla{args.semilla}_n{args.n}.csv")
    return CARPETA_SALIDA / nombre


def armar_filas(session, runs: list, muestra: list[int]) -> tuple[list[dict], list[str]]:
    ids_r = [r.id_r for r in runs]
    por_id = {r.id_r: r for r in runs}

    mensajes = {m.id_m: m for m in crud.mensajes_con_origen(session, muestra)}
    asignaciones = {(a.id_r, a.id_m): a
                    for a in crud.asignaciones_de_mensajes(session, ids_r, muestra)}
    topicos = {t.id_dt: t for t in crud.topicos_de_runs(session, ids_r)}
    resultados = crud.resultados_de_evaluaciones(session, ids_r, METODOS)
    limpios = {id_pp: crud.textos_limpios_de_mensajes(session, muestra, id_pp)
               for id_pp in {r.id_pp for r in runs}}

    avisos = []
    for run in runs:
        faltan = [m for m in METODOS if (run.id_r, m) not in resultados]
        if faltan:
            avisos.append(f"run {run.id_r} sin evaluación terminada de: {', '.join(faltan)}")

    filas = []
    for orden, id_m in enumerate(muestra, start=1):
        mensaje = mensajes[id_m]
        for id_r in ids_r:
            run = por_id[id_r]
            asignacion = asignaciones[(id_r, id_m)]
            fila_topico = topicos[asignacion.id_dt]
            topico = build_topic(fila_topico.name_dt, fila_topico.keywords_dt,
                                 fila_topico.is_outlier_dt)
            top = topico.top_words(top_n_de_cobertura(resultados, id_r))
            baseline = valor_de_topico(resultados, id_r, "assignment_coverage",
                                       "baseline", asignacion.id_dt)
            cobertura, lift_mensaje = cobertura_y_lift(
                limpios[run.id_pp].get(id_m), top, baseline)

            fila = {
                "muestra": orden,
                "id_m": id_m,
                "red": mensaje.name_sm,
                "foro": mensaje.name_f,
                "hilo": mensaje.name_t,
                "fecha": mensaje.date_m.isoformat(sep=" ") if mensaje.date_m else "",
                "mensaje": mensaje.message_m,
                "id_r": id_r,
                "modelo": nombre_modelo(run),
                "instancia": run.model_instance_1.name_mi if run.model_instance_1 else "",
                "grilla": (run.params_r or {}).get("grilla", ""),
                "id_pp": run.id_pp,
                "id_dt": asignacion.id_dt,
                "topico": fila_topico.name_dt,
                "descripcion": fila_topico.description_dt or "",
                # Las palabras como las dio el modelo (pueden ser frases), que
                # es lo que lee una persona; la cobertura usa `top`.
                "palabras": ", ".join(topico.words[:TOP_N_POR_DEFECTO]),
                "es_outlier": int(bool(fila_topico.is_outlier_dt)),
                "probabilidad": asignacion.probability_mdt,
                "cobertura_mensaje": cobertura,
                "lift_mensaje": lift_mensaje,
            }
            for columna, (metodo, campo) in METRICAS.items():
                fila[columna] = valor_de_topico(resultados, id_r, metodo, campo,
                                                asignacion.id_dt)
            filas.append(fila)
    return filas, avisos


def escribir_csv(ruta: Path, filas: list[dict]) -> None:
    ruta.parent.mkdir(parents=True, exist_ok=True)
    with ruta.open("w", encoding="utf-8-sig", newline="") as archivo:
        escritor = csv.DictWriter(archivo, fieldnames=COLUMNAS)
        escritor.writeheader()
        for fila in filas:
            escritor.writerow({k: "" if v is None else v for k, v in fila.items()})


def correr(args) -> int:
    with SessionLocal() as session:
        runs = runs_de_modelo(session)
        if args.snapshot is None:
            listar_corpus(runs)
            return 0

        elegidos = elegir_runs(runs, args)
        print(f"Corpus: snapshot {args.snapshot} · {args.desde} a {args.hasta}"
              f" · idiomas {', '.join(args.idiomas)}")
        print(f"Runs que coinciden: {len(elegidos)}")
        if not elegidos:
            print("Ningún run de modelo terminado usa esos parámetros. Corré el script "
                  "sin parámetros para ver los corpus disponibles.")
            return 1
        por_modelo = defaultdict(list)
        for run in elegidos:
            por_modelo[(run.id_pp, nombre_modelo(run))].append(run.id_r)
        for (id_pp, modelo), ids in sorted(por_modelo.items()):
            print(f"    pipeline {id_pp} · {modelo}: {len(ids)} run(s), del {ids[0]} al {ids[-1]}")

        comunes = crud.mensajes_asignados_en_todos(session, [r.id_r for r in elegidos])
        print(f"Mensajes con tópico en todos esos runs: {len(comunes)}")

        if args.semilla is None or args.n is None:
            print("\nSin --semilla y --n no se saca la muestra.")
            return 0
        if args.n > len(comunes):
            print(f"No alcanzan los mensajes: se pidieron {args.n} y hay {len(comunes)}.")
            return 1

        # `comunes` viene ordenado por id_m, así que la semilla basta para
        # repetir la muestra.
        muestra = sorted(random.Random(args.semilla).sample(comunes, args.n))
        filas, avisos = armar_filas(session, elegidos, muestra)

    ruta = Path(args.salida) if args.salida else ruta_por_defecto(args)
    escribir_csv(ruta, filas)
    for aviso in avisos:
        print(f"Aviso: {aviso}")
    print(f"\n{len(muestra)} mensaje(s) × {len(elegidos)} run(s) = {len(filas)} fila(s)"
          f" en {ruta}")
    return 0


def fecha(texto: str) -> str:
    """Valida AAAA-MM-DD y la devuelve como string, igual que en `params_r`."""
    return date.fromisoformat(texto).isoformat()


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Muestra al azar de mensajes de un corpus para evaluación humana.")
    parser.add_argument("--snapshot", type=int, help="id_ss del corpus")
    parser.add_argument("--desde", type=fecha, help="fecha_inicio de params_r (AAAA-MM-DD)")
    parser.add_argument("--hasta", type=fecha, help="fecha_fin de params_r (AAAA-MM-DD)")
    parser.add_argument("--idiomas", nargs="+", default=["es"], help="idiomas de params_r")
    parser.add_argument("--pipeline", type=int, nargs="+", help="sólo estos id_pp")
    parser.add_argument("--modelo", nargs="+", help="sólo estos modelos (name_mdl)")
    parser.add_argument("--runs", type=int, nargs="+", help="sólo estos id_r")
    parser.add_argument("--semilla", type=int, help="semilla del muestreo")
    parser.add_argument("--n", type=int, help="cantidad de mensajes")
    parser.add_argument("--salida", help="ruta del CSV")
    args = parser.parse_args()

    if args.snapshot is not None and (args.desde is None or args.hasta is None):
        parser.error("--snapshot va con --desde y --hasta")
    if args.n is not None and args.n <= 0:
        parser.error("--n tiene que ser mayor que 0")
    return correr(args)


if __name__ == "__main__":
    sys.exit(main())
