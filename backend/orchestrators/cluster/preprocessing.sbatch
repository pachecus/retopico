#!/bin/bash
# Preprocesa una corrida exportada desde el frontend. Lo lanza lanzar.sh.
#   Entrada: ~/proyect/input/run_<ID>_mensajes.csv y run_<ID>_config.yaml
#   Salida:  ~/proyect/output/run_<ID>_procesado.csv
# Para más recursos, sin editar esto: sbatch --time=48:00:00 preprocessing.sbatch <ID>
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

ID="${1:?falta el ID de la corrida: sbatch preprocessing.sbatch <ID>}"
PROYECTO="${HOME}/proyect"
# SLURM corre una copia de este archivo: dónde está el repo lo dice lanzar.sh.
REPO="${REPO_DIR:-${PROYECTO}/uy-social-topic-modeling}"

export INPUT_CSV="${PROYECTO}/input/run_${ID}_mensajes.csv"
export CONFIG_FILE="${PROYECTO}/input/run_${ID}_config.yaml"
export OUTPUT_CSV="${PROYECTO}/output/run_${ID}_procesado.csv"
export SINGULARITY_IMAGE="${PROYECTO}/python311.sif"
export LOGS_DIR="${PROYECTO}/logs"
# Así relanzar es seguro: sigue desde el último checkpoint, o no hace nada si ya terminó.
export REANUDAR=1

echo "=== corrida ${ID}: preprocesamiento | nodo $(hostname)"
bash "${REPO}/backend/orchestrators/cluster/cluster_preprocessing/run.sh"
