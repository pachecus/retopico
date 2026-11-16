#!/usr/bin/env bash
# Lanza los jobs de una corrida exportada desde el frontend, según su
# configuración: preprocesamiento, modelo, o los dos encadenados. Valida todo
# antes de lanzar nada, y relanzar el mismo ID es seguro. Ver README.md.
#
#   bash ~/proyect/uy-social-topic-modeling/backend/orchestrators/cluster/lanzar.sh <ID>
#
# Para darle más recursos al job del modelo (un LLM grande, un corpus grande),
# sin tocar el del preprocesamiento:
#   MEM_MODELO=32G TIEMPO_MODELO=12:00:00 bash .../lanzar.sh <ID>
#
# Para que el job del modelo arranque recién cuando otro terminó bien (en una
# grilla, el que calcula los embeddings que comparten las demás):
#   DEPENDE_DE=<job> bash .../lanzar.sh <ID>
# El job del modelo queda anotado en ~/proyect/logs/modelo-<ID>.job.

set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" &>/dev/null && pwd)"
# Para los .sbatch, que no pueden deducirlo: SLURM corre una copia.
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
[[ -z "${DEPENDE_DE:-}" || "${DEPENDE_DE}" =~ ^[0-9]+$ ]] || fail "DEPENDE_DE tiene que ser el número de un job, recibió '${DEPENDE_DE}'."

# En el YAML de la API, las claves de primer nivel van en la columna 0 y las de
# `modelo:` con dos espacios: alcanza con grep y awk (el login no tiene Python).
trae() { grep -q "^$1:" "${CONFIG}"; }
de_modelo() {
    awk -v c="  $1: " '/^modelo:/ { b = 1; next } /^[^ ]/ { b = 0 }
        b && index($0, c) == 1 { print substr($0, length(c) + 1); exit }' "${CONFIG}"
}

# ── Validar ──────────────────────────────────────────────────────────────────
PREPROCESA=0
MODELA=0
trae pipeline && PREPROCESA=1
trae modelo && MODELA=1
[[ ${PREPROCESA} -eq 1 || ${MODELA} -eq 1 ]] || fail "${CONFIG} no trae 'pipeline:' ni 'modelo:': no hay nada para correr."

if [[ ${PREPROCESA} -eq 1 ]]; then
    [[ -f "${MENSAJES}" ]] || fail "la configuración pide preprocesar, pero no está ${MENSAJES}. Subí el CSV de mensajes, no el de textos."
elif [[ ! -f "${TEXTOS}" ]]; then
    fail "el preprocesamiento ya estaba hecho, así que hace falta ${TEXTOS}. Subí el CSV de textos."
fi

# Los nodos corren sin red (HF_HUB_OFFLINE=1 en modeling.sbatch): los modelos de
# HuggingFace de la corrida (el LLM, el de embeddings) tienen que estar en el
# caché antes de lanzar, o el job espera en la cola para fallar al arrancar.
if [[ ${MODELA} -eq 1 ]]; then
    bash "${SCRIPT_DIR}/preparar_modelos.sh" --verificar "${ID}" \
        || fail "faltan esos modelos en ${PROYECTO}/hf_cache, y los nodos no tienen red. Llevalos desde tu PC con scp: ver \"Los modelos de HuggingFace\" en ${SCRIPT_DIR}/README.md"
fi

MODELO_ENTRENADO=""
if [[ ${MODELA} -eq 1 && "$(de_modelo entrenar)" == "false" ]]; then
    ENTRENO="$(de_modelo run_entrenamiento)"
    ID_MI="$(de_modelo id_mi)"
    [[ -n "${ENTRENO}" && -n "${ID_MI}" ]] || fail "la corrida es de inferencia, pero la configuración no dice qué corrida entrenó la instancia. Volvé a bajar el YAML desde el frontend."
    # Si se entrenó acá, en su salida; si no (o se borró), en input/, donde lo
    # deja el scp del frontend.
    CANDIDATOS=()
    if [[ "$(de_modelo entrenamiento_en_cluster)" == "true" ]]; then
        CANDIDATOS+=("${PROYECTO}/output/run_${ENTRENO}_modelo/modelo.pkl" "${PROYECTO}/output/run_${ENTRENO}_modelo/modelo")
    fi
    CANDIDATOS+=("${PROYECTO}/input/modelo_${ID_MI}.pkl" "${PROYECTO}/input/modelo_${ID_MI}.zip")
    for candidato in "${CANDIDATOS[@]}"; do
        if [[ -e "${candidato}" ]]; then
            MODELO_ENTRENADO="${candidato}"
            break
        fi
    done
    if [[ -z "${MODELO_ENTRENADO}" ]]; then
        if [[ "$(de_modelo entrenamiento_en_cluster)" == "true" ]]; then
            fail "la corrida es de inferencia con el modelo que entrenó la corrida ${ENTRENO}, pero no está en ${PROYECTO}/output/run_${ENTRENO}_modelo/ (¿se borró?). Si lo trajiste a tu PC, subilo a ${PROYECTO}/input/ como modelo_${ID_MI}.pkl (o modelo_${ID_MI}.zip si es una carpeta: BERTopic, ETM)."
        fi
        fail "la corrida es de inferencia con el modelo que entrenó la corrida ${ENTRENO} en una PC, y no está en ${PROYECTO}/input/: subilo con el comando que da el frontend (modelo_${ID_MI}.pkl, o modelo_${ID_MI}.zip si es una carpeta: BERTopic, ETM)."
    fi
fi

# ── Lanzar ───────────────────────────────────────────────────────────────────
mkdir -p "${PROYECTO}/output" "${PROYECTO}/logs"

# --parsable devuelve "id" o "id;cluster".
lanzar() { sbatch --parsable --output="${PROYECTO}/logs/%x-%j.out" "$@" | cut -d';' -f1; }

# Sólo para el job del modelo: pisan los #SBATCH de modeling.sbatch.
RECURSOS_MODELO=()
[[ -n "${MEM_MODELO:-}" ]] && RECURSOS_MODELO+=(--mem="${MEM_MODELO}")
[[ -n "${TIEMPO_MODELO:-}" ]] && RECURSOS_MODELO+=(--time="${TIEMPO_MODELO}")

ZIP="${PROYECTO}/output/run_${ID}_modelo.zip"
CON_MODELO=""
[[ -n "${MODELO_ENTRENADO}" ]] && CON_MODELO=", con el modelo de ${MODELO_ENTRENADO}"
ESPERA=""
[[ -n "${DEPENDE_DE:-}" ]] && ESPERA=", arranca cuando el ${DEPENDE_DE} termine bien"

# De quién depende el job del modelo. Si uno de ellos falla, SLURM lo cancela en
# vez de dejarlo en cola para siempre.
dependencia_modelo() {
    local de=("$@")
    [[ -n "${DEPENDE_DE:-}" ]] && de+=("${DEPENDE_DE}")
    [[ ${#de[@]} -eq 0 ]] && return 0
    local IFS=:
    echo "--dependency=afterok:${de[*]} --kill-on-invalid-dep=yes"
}

if [[ ${PREPROCESA} -eq 1 ]]; then
    PRE="$(lanzar --job-name="preproc-${ID}" "${SCRIPT_DIR}/preprocessing.sbatch" "${ID}")"
    echo "Preprocesamiento: job ${PRE} -> ${PROCESADO}"
    if [[ ${MODELA} -eq 1 ]]; then
        MOD="$(lanzar --job-name="modelo-${ID}" ${RECURSOS_MODELO[@]+"${RECURSOS_MODELO[@]}"} \
            $(dependencia_modelo "${PRE}") \
            "${SCRIPT_DIR}/modeling.sbatch" "${ID}" "${PROCESADO}" "${MODELO_ENTRENADO}")"
        echo "Modelo:           job ${MOD}, arranca cuando el ${PRE} termine bien${ESPERA:+ (y el ${DEPENDE_DE})}${CON_MODELO} -> ${ZIP}"
    fi
else
    # Sin CSV, modeling.sbatch usa el de textos.
    MOD="$(lanzar --job-name="modelo-${ID}" ${RECURSOS_MODELO[@]+"${RECURSOS_MODELO[@]}"} \
        $(dependencia_modelo) \
        "${SCRIPT_DIR}/modeling.sbatch" "${ID}" "" "${MODELO_ENTRENADO}")"
    echo "Modelo: job ${MOD}${ESPERA}${CON_MODELO} -> ${ZIP}"
fi
# Para que otro lanzamiento pueda esperar a este (DEPENDE_DE).
[[ ${MODELA} -eq 1 ]] && echo "${MOD}" > "${PROYECTO}/logs/modelo-${ID}.job"

echo "Para ver cómo va: squeue -u ${USER}   (logs en ${PROYECTO}/logs)"
if [[ -n "${NOTIFICAR_A:-}" ]]; then
    echo "Correos de inicio y fin de cada job a: ${NOTIFICAR_A}"
else
    echo "Sin correos: para recibirlos, agregá 'export NOTIFICAR_A=tu@correo' a ~/.bashrc"
fi
