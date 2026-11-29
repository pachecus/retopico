"""Vuelve a encolar las evaluaciones de los runs que tienen un resultado de una
versión anterior a `RESULTS_VERSION` (ver `lib/evaluation/manager.py`).

Cuando cambia el criterio de un método sube la versión, y lo ya guardado deja
de ser comparable con lo nuevo. Esto encola todo lo viejo de una vez y termina:
el orquestador de procesamiento lo va calculando en sus ciclos.

Habla con la API (`POST /runs/{id_r}/evaluations` con `force`), no con la base:
pasa por las mismas validaciones que el botón "Recalcular" de Tópicos. Sólo usa
la librería estándar, así que corre igual desde la máquina o desde el
contenedor. Sin parámetros encola todo lo viejo de todos los runs:

    python backend/orchestrators/processing/recalcular_evaluaciones.py

Parámetros (se pueden combinar):

--dry-run
    Muestra qué se recalcularía, run por run y método por método, sin encolar
    nada. Conviene correrlo antes:

        python backend/orchestrators/processing/recalcular_evaluaciones.py --dry-run

--runs ID [ID ...]
    Sólo estos runs (`id_r`), en vez de todos los de modelo terminados. Sirve
    para probar con uno antes de encolar todo:

        python backend/orchestrators/processing/recalcular_evaluaciones.py --runs 301 300

--version N
    La versión objetivo: se encola lo que tenga una versión menor. Por defecto
    es `RESULTS_VERSION` de `lib/evaluation`, así que casi nunca hace falta.
    Por ejemplo, para recalcular sólo lo que todavía esté en la versión 1:

        python backend/orchestrators/processing/recalcular_evaluaciones.py --version 2

--api URL
    La API a la que se le pide. Por defecto `API_BASE_URL` o
    `http://127.0.0.1:8404`, la que publica docker-compose en la máquina.
    Desde el contenedor del orquestador, la API se llama `api`:

        docker compose exec processing_orchestrator python recalcular_evaluaciones.py --api http://api:8404

Mientras dura el recálculo:

- Recalcular borra el resultado anterior hasta que llega el nuevo, así que los
  runs encolados se ven sin métricas en Tópicos y en el Dashboard.
- El orquestador atiende las evaluaciones antes que los runs: no arranca ningún
  run de modelo hasta vaciar la cola.

Idempotente: sólo encola lo que tiene una versión anterior y no está ya en
cola, así que se puede volver a correr sin duplicar nada. Sólo toca
evaluaciones que ya existen: un método que nunca se aplicó a un run no se
calcula acá.

IMPORTANTE: La mayor parte del tiempo la pasa esperando el ciclo del orquestrador. 
Recomendado bajar la constante "INTERVALO_SEGUNDOS" a 1 en backend/orchestrators/processing/main.py
mientras se ejecuta, y luego retornarla al valor normal.
"""

import argparse
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

# `lib/` está dos carpetas arriba en el repo (backend/lib) y al lado en el
# contenedor (/app/lib, que ya está en el path por ser la carpeta del script).
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from lib.evaluation.manager import RESULTS_VERSION  # noqa: E402
from lib.dominio.estados import FINISHED, READY, RUNNING  # noqa: E402

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

API = os.getenv("API_BASE_URL", "http://127.0.0.1:8404")

EN_CURSO = (READY, RUNNING)


def pedir(api: str, metodo: str, ruta: str, cuerpo: dict | None = None):
    """La respuesta de la API ya decodificada. **Lanza** `RuntimeError` con el
    `detail` de la API si responde con error."""
    datos = json.dumps(cuerpo).encode() if cuerpo is not None else None
    request = urllib.request.Request(
        f"{api}{ruta}", data=datos, method=metodo,
        headers={"Content-Type": "application/json"} if datos else {},
    )
    try:
        with urllib.request.urlopen(request, timeout=60) as respuesta:
            return json.loads(respuesta.read() or "null")
    except urllib.error.HTTPError as e:
        try:
            detalle = json.loads(e.read()).get("detail")
        except (ValueError, AttributeError):
            detalle = e.reason
        raise RuntimeError(f"{metodo} {ruta}: {e.code} {detalle}") from None
    except urllib.error.URLError as e:
        raise RuntimeError(f"No se puede conectar a la API en {api}: {e.reason}") from None


def viejas(evaluaciones: list[dict], version: int) -> list[dict]:
    """Las evaluaciones de un run que hay que recalcular: las que tienen un
    resultado (o un error) de una versión anterior. Las que están en cola o
    corriendo se dejan: ya van a salir con la versión nueva."""
    return [
        ev for ev in evaluaciones
        if ev["status_ev"] not in EN_CURSO
        and (ev.get("results_ev") or {}).get("version", 0) < version
    ]


def correr(api: str, version: int, runs_pedidos: list[int] | None, dry_run: bool) -> None:
    runs = [r for r in pedir(api, "GET", "/runs")
            if r.get("id_mi") is not None and r["status_r"] == FINISHED]
    if runs_pedidos:
        runs = [r for r in runs if r["id_r"] in runs_pedidos]

    # Primero se mira todo, para mostrar cuánto hay antes de encolar nada.
    plan = []
    for run in runs:
        evaluaciones = pedir(api, "GET", f"/runs/{run['id_r']}/evaluations")
        if pendientes := viejas(evaluaciones, version):
            plan.append((run, pendientes))

    total = sum(len(p) for _, p in plan)
    print(f"Versión de resultados: {version}. Runs de modelo terminados: {len(runs)}.")
    print(f"A recalcular: {total} evaluación(es) en {len(plan)} run(s).")
    if not plan:
        return

    if dry_run:
        print()
        for run, pendientes in plan:
            nombres = ", ".join(ev["name_em"] for ev in pendientes)
            print(f"  #{run['id_r']} {run.get('modelo') or '—'}: {nombres}")
        print("\n--dry-run: no se encoló nada.")
        return

    encoladas, fallidas = 0, []
    for run, pendientes in plan:
        for ev in pendientes:
            try:
                pedir(api, "POST", f"/runs/{run['id_r']}/evaluations",
                      {"id_em": ev["id_em"], "force": True})
                encoladas += 1
            except RuntimeError as e:
                # Otro la encoló entre que se miró y ahora, o el run cambió:
                # se sigue con el resto.
                fallidas.append((run["id_r"], ev["name_em"], str(e)))
        print(f"  #{run['id_r']}: encoladas", flush=True)

    print(f"\nEncoladas: {encoladas} de {total}. El orquestador las va calculando; el "
          "avance se ve en Tópicos y en el Dashboard.")
    if fallidas:
        print(f"{len(fallidas)} no se pudieron encolar:")
        for id_r, nombre, motivo in fallidas:
            print(f"  #{id_r} {nombre}: {motivo}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--api", default=API, help=f"URL de la API (default: {API}).")
    parser.add_argument("--dry-run", action="store_true",
                        help="Muestra qué se recalcularía, sin encolar nada.")
    parser.add_argument("--runs", type=int, nargs="+",
                        help="Sólo estos runs (id_r). Por defecto, todos los de modelo terminados.")
    parser.add_argument("--version", type=int, default=RESULTS_VERSION,
                        help=f"Versión objetivo (default: {RESULTS_VERSION}, la de lib/evaluation).")
    args = parser.parse_args()

    try:
        correr(args.api.rstrip("/"), args.version, args.runs, args.dry_run)
    except RuntimeError as e:
        print(f"\nERROR: {e}")
        raise SystemExit(1)


if __name__ == "__main__":
    main()
