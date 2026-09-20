#!/usr/bin/env bash
#
# Orquestador de una corrida puntual de preprocesamiento standalone, para el
# cluster contratado para cargas pesadas (sin Postgres, sin lib.db_manager,
# sin API ni frontend levantados). Análogo a lo que hacen main.py + su
# Dockerfile en orchestrators/processing, pero sin Docker y sin loop de
# polling: esto es un job de una sola pasada, no un daemon.
#
# Dos backends posibles para el virtualenv, elegidos con la variable de
# entorno SINGULARITY_IMAGE:
#
#   - Sin SINGULARITY_IMAGE: usa el Python del sistema del cluster vía
#     `virtualenv-3` (regla del cluster para paquetes con pip). Sirve
#     únicamente si ese Python del sistema es lo bastante nuevo para el
#     proyecto (hoy, en este cluster, es 3.4.9 y NO alcanza: el código usa
#     sintaxis de 3.9/3.10+).
#   - Con SINGULARITY_IMAGE=/ruta/a/python311.sif: arma el venv y corre todo
#     adentro de esa imagen (alternativa que sugieren las reglas del cluster
#     cuando compilar una versión propia es muy difícil). Ver
#     setup-cluster.md para cómo bajar la imagen con `singularity pull`.
#
# SINGULARITY_ARGS (opcional): argumentos extra para `singularity exec`, por
# ejemplo binds adicionales ("--bind /otro/disco:/otro/disco"). Se expande
# sin comillas, así que no uses espacios dentro de un mismo bind.
#
# LOGS_DIR (opcional): dónde `lib.joblog.JobLog` escribe los `.jsonl` de la
# corrida. Default: "<esta carpeta>/logs". El default de la librería
# ("/app/logs") es de Docker y no sirve acá — ver más abajo.
#
# Este script NO crea ni instala el virtualenv por su cuenta como parte de
# una corrida normal. Según las reglas del cluster, un entorno virtual se
# arma pidiendo un trabajo interactivo (interactive -gn), nunca a mano en el
# nodo de login ni dentro de un job batch/array. Por eso hay dos modos de
# uso:
#
#   1) Setup (una sola vez, DENTRO de un trabajo interactivo):
#        interactive -gn
#        ./run.sh --setup
#        # o, con Singularity:
#        SINGULARITY_IMAGE="${HOME}/proyect/python311.sif" ./run.sh --setup
#
#   2) Corrida real (normalmente vía sbatch, pero también sirve interactivo):
#        ./run.sh --input mensajes.csv --config pipeline.yaml --output procesado.csv
#        ./run.sh --input mensajes.csv --config pipeline.yaml --output procesado.csv --batch-size 5000
#
# También acepta los tres primeros por variable de entorno (útil para un job
# de cluster que no arma una línea de comandos):
#   INPUT_CSV=mensajes.csv CONFIG_FILE=pipeline.yaml OUTPUT_CSV=procesado.csv ./run.sh
#
# Un flag explícito siempre pisa a la variable de entorno equivalente.
# SINGULARITY_IMAGE (si se usa) tiene que ser la MISMA en --setup y en la
# corrida real: el venv se arma con el Python de esa imagen, así que correrlo
# después con otra imagen (o sin ninguna) rompe.

set -euo pipefail

# ── Resolución de rutas ──────────────────────────────────────────────────────
# Todo relativo a la ubicación real del script (no al cwd desde donde se lo
# invoca), para que "cd algo/raro && ./run.sh" siga funcionando.
SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" &>/dev/null && pwd)"
# backend/ es dos niveles arriba de orchestrators/processing_standalone/.
BACKEND_DIR="$(cd -- "${SCRIPT_DIR}/../.." &>/dev/null && pwd)"

VENV_DIR="${SCRIPT_DIR}/.venv"
SINGULARITY_IMAGE="${SINGULARITY_IMAGE:-}"
SINGULARITY_ARGS="${SINGULARITY_ARGS:-}"

# lib.joblog.JobLog escribe en $LOGS_DIR/<area>/<nombre>.jsonl, con default
# "/app/logs" (ver lib/joblog/jsonl.py) — un default pensado para el
# orquestador real, que corre en Docker con WORKDIR /app. Acá esa ruta no
# existe (y, corriendo vía Singularity, tampoco sería escribible: el
# filesystem de la imagen se monta de solo lectura). Si no viene seteada por
# variable de entorno, la mandamos a una carpeta propia del proyecto.
LOGS_DIR="${LOGS_DIR:-${SCRIPT_DIR}/logs}"

log() {
    # Mismo estilo que main.py del orquestador real: "[YYYY-MM-DD HH:MM:SS] ...".
    printf '[%s] %s\n' "$(date '+%Y-%m-%d %H:%M:%S')" "$1"
}

fail() {
    log "error: $1"
    exit 1
}

if [[ -n "${SINGULARITY_IMAGE}" ]]; then
    [[ -f "${SINGULARITY_IMAGE}" ]] || fail "SINGULARITY_IMAGE apunta a un archivo que no existe: ${SINGULARITY_IMAGE}"
    command -v singularity >/dev/null 2>&1 || fail "SINGULARITY_IMAGE está seteada pero no se encontró el comando 'singularity' en el PATH."
fi

# ── Invocación de Python, con o sin contenedor ──────────────────────────────
# Un único punto de decisión: todo lo demás en el script llama a
# run_python(...) sin preocuparse de si hay Singularity de por medio o no.
# Nunca se activa el venv con "source .../activate" (ese script lee $PS1, que
# bajo "set -u" puede no estar definida en un contexto no interactivo) — en
# cambio se invoca directo el binario del venv.
run_python() {
    if [[ -n "${SINGULARITY_IMAGE}" ]]; then
        singularity exec ${SINGULARITY_ARGS} "${SINGULARITY_IMAGE}" "${VENV_DIR}/bin/python3" "$@"
    else
        "${VENV_DIR}/bin/python3" "$@"
    fi
}

# ── Chequeo de "trabajo interactivo" ────────────────────────────────────────
# No hay forma 100% infalible de saber si estamos en un trabajo interactivo,
# pero sí podemos descartar los dos casos que las reglas del cluster prohíben
# para instalar cosas:
#   a) correr esto directo en el nodo de login (no hay asignación de SLURM), y
#   b) correr esto dentro de un job batch/array de sbatch (no hay TTY: la
#      salida va a un archivo, no a una terminal).
# Un trabajo interactivo (salloc/srun, o el alias del cluster "interactive
# -gn") sí corre dentro de una asignación de SLURM y con una terminal
# adjunta. Aplica igual con o sin Singularity: instalar paquetes (adentro o
# afuera de un contenedor) es trabajo de setup, no de un job batch.
require_interactive_job() {
    if [[ -z "${SLURM_JOB_ID:-}" ]]; then
        fail "esto no parece correr dentro de una asignación de SLURM (no hay \$SLURM_JOB_ID). Las reglas del cluster piden armar el virtualenv desde un trabajo interactivo: corré 'interactive -gn' y después './run.sh --setup'."
    fi
    if [[ ! -t 0 ]]; then
        fail "esto no parece correr en una sesión interactiva (no hay TTY en stdin). No armes el virtualenv desde un job batch/array de sbatch: pedí 'interactive -gn' y corré './run.sh --setup' ahí adentro."
    fi
}

# ── Setup: crear el virtualenv e instalar dependencias (solo interactivo) ──
run_setup() {
    require_interactive_job

    if [[ -d "${VENV_DIR}" ]]; then
        log "el virtualenv ya existe en ${VENV_DIR}, no se recrea (borralo a mano primero si querés uno limpio, por ejemplo si cambiaste de SINGULARITY_IMAGE)"
    elif [[ -n "${SINGULARITY_IMAGE}" ]]; then
        log "creando virtualenv en ${VENV_DIR} con el Python de ${SINGULARITY_IMAGE}"
        singularity exec ${SINGULARITY_ARGS} "${SINGULARITY_IMAGE}" python3 -m venv "${VENV_DIR}"
    else
        command -v virtualenv-3 >/dev/null 2>&1 \
            || fail "no se encontró 'virtualenv-3' en el PATH, y no seteaste SINGULARITY_IMAGE como alternativa. Revisá 'module avail python' o usá Singularity (ver setup-cluster.md)."
        log "creando virtualenv en ${VENV_DIR} con virtualenv-3"
        virtualenv-3 "${VENV_DIR}"
    fi

    log "confirmando versión de Python del venv"
    run_python --version

    # Solo lo que necesita lib/preprocessing (pyspellchecker, autocorrect) más
    # lo propio de este ejecutor (PyYAML). Nada de lib/db_manager ni de
    # scraping: el cluster no levanta esa infraestructura.
    log "instalando dependencias (lib/preprocessing + ejecutor standalone)"
    run_python -m pip install --quiet --upgrade pip
    run_python -m pip install --quiet -r "${BACKEND_DIR}/lib/preprocessing/requirements.txt"
    run_python -m pip install --quiet -r "${SCRIPT_DIR}/requirements.txt"

    log "setup terminado OK. Ya podés lanzar corridas (por sbatch o interactivas) con --input/--config/--output."
    if [[ -n "${SINGULARITY_IMAGE}" ]]; then
        log "recordá exportar la misma SINGULARITY_IMAGE (${SINGULARITY_IMAGE}) al correr el job real."
    fi
}

# ── Argumentos ───────────────────────────────────────────────────────────────
# Variables de entorno como default; los flags, si se pasan, tienen prioridad.
INPUT_CSV="${INPUT_CSV:-}"
CONFIG_FILE="${CONFIG_FILE:-}"
OUTPUT_CSV="${OUTPUT_CSV:-}"
BATCH_SIZE="${BATCH_SIZE:-}"
DO_SETUP=0

while [[ $# -gt 0 ]]; do
    case "$1" in
        --setup)
            DO_SETUP=1
            shift
            ;;
        --input)
            INPUT_CSV="$2"
            shift 2
            ;;
        --config)
            CONFIG_FILE="$2"
            shift 2
            ;;
        --output)
            OUTPUT_CSV="$2"
            shift 2
            ;;
        --batch-size)
            BATCH_SIZE="$2"
            shift 2
            ;;
        -h|--help)
            grep '^#' "${BASH_SOURCE[0]}" | sed -e '1d' -e 's/^# \{0,1\}//'
            exit 0
            ;;
        *)
            fail "argumento desconocido: $1 (ver --help)"
            ;;
    esac
done

if [[ ${DO_SETUP} -eq 1 ]]; then
    run_setup
    exit 0
fi

[[ -n "${INPUT_CSV}" ]] || fail "falta --input (o la variable de entorno INPUT_CSV): CSV de entrada."
[[ -n "${CONFIG_FILE}" ]] || fail "falta --config (o la variable de entorno CONFIG_FILE): archivo de configuración YAML."
[[ -n "${OUTPUT_CSV}" ]] || fail "falta --output (o la variable de entorno OUTPUT_CSV): ruta del CSV de salida."

# ── Validación temprana de archivos de entrada ───────────────────────────────
# Falla acá, antes de gastar tiempo, si el CSV, la config o el venv no están
# — mismo espíritu que la validación de columnas/módulo dentro del Python: un
# error accionable antes de arrancar, no a mitad de la corrida.
[[ -f "${INPUT_CSV}" ]] || fail "no se encontró el CSV de entrada: ${INPUT_CSV}"
[[ -f "${CONFIG_FILE}" ]] || fail "no se encontró el archivo de configuración: ${CONFIG_FILE}"

# Chequea que el venv esté armado, sin romperse con el caso Singularity: si
# el venv se creó con el Python de DENTRO de un contenedor, .venv/bin/python3
# es un symlink a una ruta que solo existe dentro de esa imagen (por ejemplo
# /usr/local/bin/python3.11) — no existe como archivo en el host. "-f" sigue
# el symlink y fallaría igual con el venv perfectamente sano, así que acá
# alcanza con confirmar que la entrada existe como symlink O como archivo
# regular, sin exigir que el symlink resuelva en el host.
venv_parece_armado() {
    [[ -d "${VENV_DIR}" ]] || return 1
    [[ -L "${VENV_DIR}/bin/python3" || -e "${VENV_DIR}/bin/python3" ]]
}

venv_parece_armado \
    || fail "no existe (o está incompleto) el virtualenv en ${VENV_DIR}. Corré primero, dentro de un trabajo interactivo: 'interactive -gn' y después './run.sh --setup' (con la misma SINGULARITY_IMAGE si corresponde)."

log "orquestador standalone de preprocesamiento arriba (input=${INPUT_CSV} config=${CONFIG_FILE} output=${OUTPUT_CSV})"
if [[ -n "${SINGULARITY_IMAGE}" ]]; then
    log "usando Singularity: ${SINGULARITY_IMAGE}"
fi

# ── Invocación del ejecutor Python ──────────────────────────────────────────
PYTHON_ARGS=(
    "--input" "${INPUT_CSV}"
    "--config" "${CONFIG_FILE}"
    "--output" "${OUTPUT_CSV}"
)
if [[ -n "${BATCH_SIZE}" ]]; then
    PYTHON_ARGS+=("--batch-size" "${BATCH_SIZE}")
fi

# PYTHONPATH=backend/ es lo que permite que main.py importe "lib.preprocessing"
# y "lib.joblog" como paquetes, igual que hace orchestrators/processing/main.py
# corriendo con /app (== backend/ copiado) como cwd dentro del contenedor real.
# Con Singularity, las variables de entorno del host (PYTHONPATH incluido) se
# heredan dentro del contenedor por default, así que esto funciona igual con
# o sin SINGULARITY_IMAGE.
log "arrancando ejecutor de preprocesamiento"
log "logs en ${LOGS_DIR}"
mkdir -p "${LOGS_DIR}"
export PYTHONPATH="${BACKEND_DIR}"
export LOGS_DIR
set +e
run_python "${SCRIPT_DIR}/main.py" "${PYTHON_ARGS[@]}"
EXIT_CODE=$?
set -e
unset PYTHONPATH LOGS_DIR

if [[ ${EXIT_CODE} -eq 0 ]]; then
    log "corrida terminada OK"
else
    log "corrida terminada con error (exit code ${EXIT_CODE})"
fi

# Propaga el exit code del Python: si falló, este script tiene que fallar
# visiblemente (útil para que el scheduler del cluster marque el job como
# fallido), no tragarse el error.
exit "${EXIT_CODE}"