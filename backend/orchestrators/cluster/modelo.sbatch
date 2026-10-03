#!/bin/bash
# Corre el modelo de tópicos (BTM o BERTopic) de una corrida exportada desde el
# frontend, con modeling_standalone, y deja el .zip para importar. Normalmente
# lo lanza lanzar.sh; a mano:
#   sbatch modelo.sbatch <ID> [CSV de entrada] [modelo entrenado]
#
#   Entrada: ~/proyect/input/run_<ID>_textos.csv (o el CSV que se pase, como la
#            salida del preprocesamiento cuando van encadenados; vacío = el de
#            textos) y run_<ID>_config.yaml. En una inferencia, además, el
#            modelo que se usa (lo busca lanzar.sh en la salida de la corrida
#            que entrenó la instancia).
#   Salida:  ~/proyect/output/run_<ID>_modelo/ y run_<ID>_modelo.zip
#
# Los recursos alcanzan para un rango de semanas. Para una corrida más grande
# se pisan al lanzar, sin editar esto:
#   sbatch --time=12:00:00 --mem=32768 modelo.sbatch <ID>
#SBATCH --job-name=modelo
#SBATCH --ntasks=1
#SBATCH --cpus-per-task=8
#SBATCH --mem=16384
#SBATCH --time=04:00:00
#SBATCH --tmp=10G
#SBATCH --partition=normal
#SBATCH --qos=normal
#SBATCH --output=%x-%j.out
set -euo pipefail
source /etc/profile.d/modules.sh

ID="${1:?falta el ID de la corrida: sbatch modelo.sbatch <ID> [CSV de entrada] [modelo entrenado]}"
PROYECTO="${HOME}/proyect"
# Ver el mismo comentario en preprocesar.sbatch.
REPO="${REPO_DIR:-${PROYECTO}/uy-social-topic-modeling}"

ENTRADA="${2:-${PROYECTO}/input/run_${ID}_textos.csv}"
INFERENCIA=()
if [[ -n "${3:-}" ]]; then
    INFERENCIA=(--modelo-entrenado "$3")
fi
SALIDA="${PROYECTO}/output/run_${ID}_modelo"
ZIP="${PROYECTO}/output/run_${ID}_modelo.zip"

export SINGULARITY_IMAGE="${PROYECTO}/python311.sif"
# El modelo de embeddings ya está bajado en el caché: los nodos no siempre
# tienen salida a internet.
export HF_HOME="${PROYECTO}/hf_cache" HF_HUB_OFFLINE=1
export LOGS_DIR="${PROYECTO}/logs"

echo "=== corrida ${ID}: modelo sobre ${ENTRADA} | nodo $(hostname)"
# Embeddings en /scratch, el disco local del nodo. --sobrescribir porque
# relanzar el mismo ID es rehacer el modelo, no sumarle a uno anterior.
# ${a[@]+"${a[@]}"} y no "${a[@]}": con set -u, el bash 4.2 del cluster trata
# un array vacío como variable sin definir.
bash "${REPO}/backend/orchestrators/modeling_standalone/run.sh" \
    --input "${ENTRADA}" \
    --config "${PROYECTO}/input/run_${ID}_config.yaml" \
    --salida "${SALIDA}" \
    --embeddings "/scratch/${USER}/emb_run_${ID}" \
    --sobrescribir \
    ${INFERENCIA[@]+"${INFERENCIA[@]}"}

# Solo los tres archivos que lee el importador: el modelo entrenado y los
# embeddings pesan y no hacen falta para importar.
rm -f "${ZIP}"
cd "${SALIDA}"
singularity exec "${SINGULARITY_IMAGE}" python3 -m zipfile \
    -c "${ZIP}" manifest.json topics.json assignments.csv
echo "=== listo para importar: ${ZIP}"
