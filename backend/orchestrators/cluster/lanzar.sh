#!/usr/bin/env bash
#
# Lanza en SLURM lo que necesita una corrida exportada desde el frontend, según
# lo que trae su configuración (~/proyect/input/run_<ID>_config.yaml):
#
#   - Con `pipeline:` (falta preprocesar): el preprocesamiento sobre
#     run_<ID>_mensajes.csv y, si además trae `modelo:`, el modelo encadenado,
#     que arranca solo cuando el preprocesamiento termina bien. Si el
#     preprocesamiento falla, SLURM cancela el modelo en vez de dejarlo en cola.
#   - Sin `pipeline:` (el preprocesamiento ya estaba hecho en la base): solo el
#     modelo, sobre run_<ID>_textos.csv.
#
# Uso, en el login del cluster:
#   bash ~/proyect/uy-social-topic-modeling/backend/orchestrators/cluster/lanzar.sh <ID>
#
# Relanzar el mismo ID es seguro: el preprocesamiento retoma lo que ya hizo
# (ver preprocesar.sbatch) y el modelo se rehace. Los logs de SLURM quedan en
# ~/proyect/logs, con el ID de la corrida en el nombre.

set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" &>/dev/null && pwd)"
# Los .sbatch no pueden deducir dónde está el repo (SLURM corre una copia), así
# que se les pasa por el entorno, que sbatch propaga entero.
export REPO_DIR="$(cd -- "${SCRIPT_DIR}/../../.." &>/dev/null && pwd)"
PROYECTO="${HOME}/proyect"

fail() {
    echo "error: $1" >&2
    exit 1
}

[[ $# -eq 1 && "$1" =~ ^[0-9]+$ ]] || fail "uso: bash lanzar.sh <ID de la corrida>"
ID="$1"
CONFIG="${PROYECTO}/input/run_${ID}_config.yaml"
MENSAJES="${PROYECTO}/input/run_${ID}_mensajes.csv"
TEXTOS="${PROYECTO}/input/run_${ID}_textos.csv"
PROCESADO="${PROYECTO}/output/run_${ID}_procesado.csv"

[[ -f "${CONFIG}" ]] || fail "no está ${CONFIG}: subilo con el comando que da el frontend."

# Las claves de primer nivel del YAML que exporta la API van siempre en la
# columna 0, así que alcanza con grep: el login no necesita Python ni PyYAML.
trae() { grep -q "^$1:" "${CONFIG}"; }

mkdir -p "${PROYECTO}/output" "${PROYECTO}/logs"

# --parsable devuelve "id" o "id;cluster": nos quedamos con el id.
lanzar() { sbatch --parsable --output="${PROYECTO}/logs/%x-%j.out" "$@" | cut -d';' -f1; }

if trae pipeline; then
    [[ -f "${MENSAJES}" ]] || fail "la configuración pide preprocesar, pero no está ${MENSAJES}. Subí el CSV de mensajes, no el de textos."
    PRE="$(lanzar --job-name="preproc-${ID}" "${SCRIPT_DIR}/preprocesar.sbatch" "${ID}")"
    echo "Preprocesamiento: job ${PRE} -> ${PROCESADO}"
    if trae modelo; then
        MOD="$(lanzar --job-name="modelo-${ID}" \
            --dependency="afterok:${PRE}" --kill-on-invalid-dep=yes \
            "${SCRIPT_DIR}/modelo.sbatch" "${ID}" "${PROCESADO}")"
        echo "Modelo:           job ${MOD}, arranca cuando el ${PRE} termine bien -> ${PROYECTO}/output/run_${ID}_modelo.zip"
    fi
elif trae modelo; then
    [[ -f "${TEXTOS}" ]] || fail "el preprocesamiento ya estaba hecho, así que hace falta ${TEXTOS}. Subí el CSV de textos."
    MOD="$(lanzar --job-name="modelo-${ID}" "${SCRIPT_DIR}/modelo.sbatch" "${ID}")"
    echo "Modelo: job ${MOD} -> ${PROYECTO}/output/run_${ID}_modelo.zip"
else
    fail "${CONFIG} no trae 'pipeline:' ni 'modelo:': no hay nada para correr."
fi

echo "Para ver cómo va: squeue -u ${USER}   (logs en ${PROYECTO}/logs)"
