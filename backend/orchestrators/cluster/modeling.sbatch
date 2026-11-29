#!/bin/bash
# Corre el modelo de una corrida exportada desde el frontend. Lo lanza lanzar.sh.
#   sbatch modeling.sbatch <ID> [CSV de entrada] [modelo entrenado, si infiere]
#   Salida: ~/proyect/output/run_<ID>_modelo.zip, para importar, y si entrena,
#           run_<ID>_modelo_entrenado.zip, para llevar el modelo a una PC.
# Para más recursos, sin editar esto: sbatch --time=12:00:00 --mem=32768 modeling.sbatch <ID>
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

ID="${1:?falta el ID de la corrida: sbatch modeling.sbatch <ID> [CSV de entrada] [modelo entrenado]}"
PROYECTO="${HOME}/proyect"
# Ver preprocessing.sbatch.
REPO="${REPO_DIR:-${PROYECTO}/uy-social-topic-modeling}"

ENTRADA="${2:-${PROYECTO}/input/run_${ID}_textos.csv}"
MODELO_ENTRENADO="${3:-}"
SALIDA="${PROYECTO}/output/run_${ID}_modelo"
ZIP="${PROYECTO}/output/run_${ID}_modelo.zip"
ZIP_ENTRENADO="${PROYECTO}/output/run_${ID}_modelo_entrenado.zip"
# Común a todas las corridas: las que embeben los mismos textos con el mismo modelo
# (las combinaciones de una grilla) calculan una sola vez. En el HOME y no en
# /scratch porque lo leen jobs que caen en nodos distintos.
EMBEDDINGS="${EMBEDDINGS_DIR:-${PROYECTO}/embeddings}"

export SINGULARITY_IMAGE="${PROYECTO}/python311.sif"

INFERENCIA=()
if [[ -n "${MODELO_ENTRENADO}" ]]; then
    if [[ "${MODELO_ENTRENADO}" == *.zip ]]; then
        # Una carpeta (BERTopic, ETM) subida desde una PC llega comprimida.
        rm -rf "${MODELO_ENTRENADO%.zip}"
        singularity exec "${SINGULARITY_IMAGE}" python3 -m zipfile \
            -e "${MODELO_ENTRENADO}" "$(dirname "${MODELO_ENTRENADO}")"
        MODELO_ENTRENADO="${MODELO_ENTRENADO%.zip}"
    fi
    INFERENCIA=(--modelo-entrenado "${MODELO_ENTRENADO}")
fi
# Los nodos no siempre tienen red: el modelo de embeddings ya está en el caché.
export HF_HOME="${PROYECTO}/hf_cache" HF_HUB_OFFLINE=1
export LOGS_DIR="${PROYECTO}/logs"

echo "=== corrida ${ID}: modelo sobre ${ENTRADA} | nodo $(hostname)"
# --sobrescribir: relanzar rehace el modelo. ${a[@]+"${a[@]}"} porque con set -u
# el bash 4.2 del cluster falla con un array vacío.
bash "${REPO}/backend/orchestrators/cluster/cluster_modeling/run.sh" \
    --input "${ENTRADA}" \
    --config "${PROYECTO}/input/run_${ID}_config.yaml" \
    --salida "${SALIDA}" \
    --embeddings "${EMBEDDINGS}" --embeddings-compartidos \
    --sobrescribir \
    ${INFERENCIA[@]+"${INFERENCIA[@]}"}

# Solo lo que lee el importador: el modelo y los embeddings pesan.
rm -f "${ZIP}"
cd "${SALIDA}"
singularity exec "${SINGULARITY_IMAGE}" python3 -m zipfile \
    -c "${ZIP}" manifest.json topics.json assignments.csv
echo "=== listo para importar: ${ZIP}"

# Si entrenó, el modelo aparte (con el manifiesto, que dice de qué corrida es).
if [[ -z "${MODELO_ENTRENADO}" ]]; then
    ENTRENADO="modelo.pkl"
    [[ -d modelo ]] && ENTRENADO="modelo"
    rm -f "${ZIP_ENTRENADO}"
    singularity exec "${SINGULARITY_IMAGE}" python3 -m zipfile \
        -c "${ZIP_ENTRENADO}" manifest.json "${ENTRENADO}"
    echo "=== modelo entrenado, para llevar a una PC: ${ZIP_ENTRENADO}"
fi
