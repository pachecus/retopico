#!/usr/bin/env bash
#
# Orquestador de una corrida puntual de preprocesamiento standalone, para el
# cluster contratado para cargas pesadas (sin Postgres, sin lib.db_manager,
# sin API ni frontend levantados). Análogo a lo que hacen main.py + su
# Dockerfile en orchestrators/processing, pero sin Docker y sin loop de
# polling: esto es un job de una sola pasada, no un daemon.
#
# Este script YA NO crea ni instala el virtualenv por su cuenta como parte de
# una corrida normal. Según las reglas del cluster, un entorno virtual se
# arma pidiendo un trabajo interactivo (interactive -gn) y usando
# virtualenv-3, nunca a mano en el nodo de login ni dentro de un job
# batch/array. Por eso hay dos modos de uso:
#
#   1) Setup (una sola vez, DENTRO de un trabajo interactivo):
#        interactive -gn
#        ./run.sh --setup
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

set -euo pipefail

# ── Resolución de rutas ──────────────────────────────────────────────────────
# Todo relativo a la ubicación real del script (no al cwd desde donde se lo
# invoca), para que "cd algo/raro && ./run.sh" siga funcionando.
SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" &>/dev/null && pwd)"
# backend/ es dos niveles arriba de orchestrators/processing_standalone/.
BACKEND_DIR="$(cd -- "${SCRIPT_DIR}/../.." &>/dev/null && pwd)"

VENV_DIR="${SCRIPT_DIR}/.venv"

log() {
    # Mismo estilo que main.py del orquestador real: "[YYYY-MM-DD HH:MM:SS] ...".
    printf '[%s] %s\n' "$(date '+%Y-%m-%d %H:%M:%S')" "$1"
}

fail() {
    log "error: $1"
    exit 1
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
# adjunta.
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
        log "el virtualenv ya existe en ${VENV_DIR}, no se recrea (borralo a mano primero si querés uno limpio)"
    else
        command -v virtualenv-3 >/dev/null 2>&1 \
            || fail "no se encontró 'virtualenv-3' en el PATH. Puede hacer falta un 'module load' del Python del cluster antes de --setup (revisá 'module avail python')."
        log "creando virtualenv en ${VENV_DIR} con virtualenv-3"
        virtualenv-3 "${VENV_DIR}"
    fi

    # El script "activate" de virtualenv lee $PS1, que puede estar sin definir
    # bajo "set -u" (nounset) en un script no interactivo. Bajamos nounset
    # solo para el source, para no tocar el resto de las protecciones de
    # set -euo pipefail.
    # shellcheck disable=SC1091
    set +u
    source "${VENV_DIR}/bin/activate"
    set -u

    # Solo lo que necesita lib/preprocessing (pyspellchecker, autocorrect) más
    # lo propio de este ejecutor (PyYAML). Nada de lib/db_manager ni de
    # scraping: el cluster no levanta esa infraestructura.
    log "instalando dependencias (lib/preprocessing + ejecutor standalone)"
    pip install --quiet --upgrade pip
    pip install --quiet -r "${BACKEND_DIR}/lib/preprocessing/requirements.txt"
    pip install --quiet -r "${SCRIPT_DIR}/requirements.txt"

    deactivate
    log "setup terminado OK. Ya podés lanzar corridas (por sbatch o interactivas) con --input/--config/--output."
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

[[ -d "${VENV_DIR}" && -f "${VENV_DIR}/bin/activate" ]] \
    || fail "no existe (o está incompleto) el virtualenv en ${VENV_DIR}. Corré primero, dentro de un trabajo interactivo: 'interactive -gn' y después './run.sh --setup'."

log "orquestador standalone de preprocesamiento arriba (input=${INPUT_CSV} config=${CONFIG_FILE} output=${OUTPUT_CSV})"

# Mismo motivo que en --setup: "activate" lee $PS1, que puede no estar
# definida bajo "set -u" en un script no interactivo.
# shellcheck disable=SC1091
set +u
source "${VENV_DIR}/bin/activate"
set -u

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
log "arrancando ejecutor de preprocesamiento"
set +e
PYTHONPATH="${BACKEND_DIR}" python3 "${SCRIPT_DIR}/main.py" "${PYTHON_ARGS[@]}"
EXIT_CODE=$?
set -e

deactivate

if [[ ${EXIT_CODE} -eq 0 ]]; then
    log "corrida terminada OK"
else
    log "corrida terminada con error (exit code ${EXIT_CODE})"
fi

# Propaga el exit code del Python: si falló, este script tiene que fallar
# visiblemente (útil para que el scheduler del cluster marque el job como
# fallido), no tragarse el error.
exit "${EXIT_CODE}"