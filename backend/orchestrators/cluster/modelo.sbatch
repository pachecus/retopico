#!/bin/bash
# Corre el modelo de tópicos (BTM o BERTopic) de una corrida exportada desde el
# frontend, con modeling_standalone, y deja el .zip para importar. Normalmente
# lo lanza lanzar.sh; a mano:
#   sbatch modelo.sbatch <ID> [CSV de entrada] [modelo entrenado]
#
#   Entrada: ~/proyect/input/run_<ID>_textos.csv (o el CSV que se pase, como la
#            salida del preprocesamiento cuando van encadenados; vacío = el de
#            textos) y run_<ID>_config.yaml. En una inferencia, además, el
#            modelo que se usa: lo busca lanzar.sh en la salida de la corrida
#            que entrenó la instancia, o en input/ si se subió desde una PC
#            (comprimido, si es una carpeta de BERTopic).
#   Salida:  ~/proyect/output/run_<ID>_modelo/ y run_<ID>_modelo.zip, el que se
#            importa. En un entrenamiento, además, run_<ID>_modelo_entrenado.zip:
#            el modelo, para traerlo a una PC e inferir allá.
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
MODELO_ENTRENADO="${3:-}"
SALIDA="${PROYECTO}/output/run_${ID}_modelo"
ZIP="${PROYECTO}/output/run_${ID}_modelo.zip"
ZIP_ENTRENADO="${PROYECTO}/output/run_${ID}_modelo_entrenado.zip"

export SINGULARITY_IMAGE="${PROYECTO}/python311.sif"

INFERENCIA=()
if [[ -n "${MODELO_ENTRENADO}" ]]; then
    if [[ "${MODELO_ENTRENADO}" == *.zip ]]; then
        # Una carpeta de BERTopic subida desde una PC viene comprimida, con la
        # carpeta adentro (modelo_<instancia>/): se descomprime al lado.
        rm -rf "${MODELO_ENTRENADO%.zip}"
        singularity exec "${SINGULARITY_IMAGE}" python3 -m zipfile \
            -e "${MODELO_ENTRENADO}" "$(dirname "${MODELO_ENTRENADO}")"
        MODELO_ENTRENADO="${MODELO_ENTRENADO%.zip}"
    fi
    INFERENCIA=(--modelo-entrenado "${MODELO_ENTRENADO}")
fi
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

# Un entrenamiento deja además el modelo aparte (modelo.pkl, o la carpeta modelo/
# de BERTopic), con el manifiesto para que la API sepa de qué corrida es: solo
# hace falta si se va a inferir con esta instancia en una PC.
if [[ -z "${MODELO_ENTRENADO}" ]]; then
    ENTRENADO="modelo.pkl"
    [[ -d modelo ]] && ENTRENADO="modelo"
    rm -f "${ZIP_ENTRENADO}"
    singularity exec "${SINGULARITY_IMAGE}" python3 -m zipfile \
        -c "${ZIP_ENTRENADO}" manifest.json "${ENTRENADO}"
    echo "=== modelo entrenado, para llevar a una PC: ${ZIP_ENTRENADO}"
fi
