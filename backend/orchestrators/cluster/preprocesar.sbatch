#!/bin/bash
# Preprocesa los mensajes de una corrida exportada desde el frontend, con
# processing_standalone. Normalmente lo lanza lanzar.sh; a mano:
#   sbatch preprocesar.sbatch <ID>
#
#   Entrada: ~/proyect/input/run_<ID>_mensajes.csv y run_<ID>_config.yaml
#   Salida:  ~/proyect/output/run_<ID>_procesado.csv
#
# Los recursos alcanzan para un rango de semanas o meses (corre en un solo
# núcleo). Para una corrida más grande se pisan al lanzar, sin editar esto:
#   sbatch --time=48:00:00 preprocesar.sbatch <ID>
#SBATCH --job-name=preproc
#SBATCH --ntasks=1
#SBATCH --cpus-per-task=1
#SBATCH --mem=4096
#SBATCH --time=12:00:00
#SBATCH --tmp=4G
#SBATCH --partition=normal
#SBATCH --qos=normal
#SBATCH --output=%x-%j.out
set -euo pipefail
source /etc/profile.d/modules.sh

ID="${1:?falta el ID de la corrida: sbatch preprocesar.sbatch <ID>}"
PROYECTO="${HOME}/proyect"
# SLURM corre una copia de este archivo, así que la ubicación del repo no se
# puede deducir del script: la pasa lanzar.sh, y si no, la del estándar.
REPO="${REPO_DIR:-${PROYECTO}/uy-social-topic-modeling}"

export INPUT_CSV="${PROYECTO}/input/run_${ID}_mensajes.csv"
export CONFIG_FILE="${PROYECTO}/input/run_${ID}_config.yaml"
export OUTPUT_CSV="${PROYECTO}/output/run_${ID}_procesado.csv"
export SINGULARITY_IMAGE="${PROYECTO}/python311.sif"
export LOGS_DIR="${PROYECTO}/logs"
# Siempre retomando, así relanzar el mismo ID es seguro: sin nada previo
# arranca de cero, con una corrida cortada sigue desde el último checkpoint, y
# con la salida ya completa no hace nada (y el modelo encadenado la usa igual).
# Si cambió el pipeline frena, en vez de mezclar dos configuraciones.
export REANUDAR=1

echo "=== corrida ${ID}: preprocesamiento | nodo $(hostname)"
bash "${REPO}/backend/orchestrators/processing_standalone/run.sh"
