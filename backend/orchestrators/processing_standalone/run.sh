#!/usr/bin/env bash
#
# Orquestador de una corrida puntual de preprocesamiento standalone, para el
# cluster contratado para cargas pesadas (sin Postgres, sin lib.db_manager,
# sin API ni frontend levantados). Análogo a lo que hacen main.py + su
# Dockerfile en orchestrators/processing, pero sin Docker y sin loop de
# polling: esto es un job de una sola pasada, no un daemon.
#
# Uso:
#   ./run.sh --input mensajes.csv --config pipeline.yaml --output procesado.csv
#   ./run.sh --input mensajes.csv --config pipeline.yaml --output procesado.csv --batch-size 5000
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
PYTHON_BIN="python3"

log() {
    # Mismo estilo que main.py del orquestador real: "[YYYY-MM-DD HH:MM:SS] ...".
    printf '[%s] %s\n' "$(date '+%Y-%m-%d %H:%M:%S')" "$1"
}

fail() {
    log "error: $1"
    exit 1
}

# ── Argumentos ───────────────────────────────────────────────────────────────
# Variables de entorno como default; los flags, si se pasan, tienen prioridad.
INPUT_CSV="${INPUT_CSV:-}"
CONFIG_FILE="${CONFIG_FILE:-}"
OUTPUT_CSV="${OUTPUT_CSV:-}"
BATCH_SIZE="${BATCH_SIZE:-}"

while [[ $# -gt 0 ]]; do
    case "$1" in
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

[[ -n "${INPUT_CSV}" ]] || fail "falta --input (o la variable de entorno INPUT_CSV): CSV de entrada."
[[ -n "${CONFIG_FILE}" ]] || fail "falta --config (o la variable de entorno CONFIG_FILE): archivo de configuración YAML."
[[ -n "${OUTPUT_CSV}" ]] || fail "falta --output (o la variable de entorno OUTPUT_CSV): ruta del CSV de salida."

# ── Validación temprana de archivos de entrada ───────────────────────────────
# Falla acá, antes de gastar tiempo preparando el venv, si el CSV o la config
# no existen — mismo espíritu que la validación de columnas/módulo dentro del
# Python: un error accionable antes de arrancar, no a mitad de la corrida.
[[ -f "${INPUT_CSV}" ]] || fail "no se encontró el CSV de entrada: ${INPUT_CSV}"
[[ -f "${CONFIG_FILE}" ]] || fail "no se encontró el archivo de configuración: ${CONFIG_FILE}"

log "orquestador standalone de preprocesamiento arriba (input=${INPUT_CSV} config=${CONFIG_FILE} output=${OUTPUT_CSV})"

# ── Entorno virtual ──────────────────────────────────────────────────────────
if [[ ! -d "${VENV_DIR}" ]]; then
    log "creando virtualenv en ${VENV_DIR}"
    "${PYTHON_BIN}" -m venv "${VENV_DIR}"
fi

# shellcheck disable=SC1091
source "${VENV_DIR}/bin/activate"

# Solo lo que necesita lib/preprocessing (pyspellchecker, autocorrect) más lo
# propio de este ejecutor (PyYAML). Nada de lib/db_manager ni de scraping: el
# cluster no levanta esa infraestructura, y no tiene sentido instalarla.
log "instalando dependencias (lib/preprocessing + ejecutor standalone)"
pip install --quiet --upgrade pip
pip install --quiet -r "${BACKEND_DIR}/lib/preprocessing/requirements.txt"
pip install --quiet -r "${SCRIPT_DIR}/requirements.txt"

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
PYTHONPATH="${BACKEND_DIR}" "${PYTHON_BIN}" "${SCRIPT_DIR}/main.py" "${PYTHON_ARGS[@]}"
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
