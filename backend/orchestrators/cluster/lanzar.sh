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
# Si el modelo es una inferencia (`entrenar: false`), usa el modelo que dejó en
# ~/proyect/output la corrida que entrenó la instancia (`run_entrenamiento`), o
# el que se subió a ~/proyect/input desde una PC (modelo_<instancia>.pkl/.zip).
#
# Todo se valida antes de lanzar el primer job: si falta algo, no se gasta un
# preprocesamiento para que después el modelo no pueda arrancar.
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
# columna 0, y las de `modelo:` con dos espacios, así que alcanza con grep y awk:
# el login no necesita Python ni PyYAML.
trae() { grep -q "^$1:" "${CONFIG}"; }
de_modelo() {
    awk -v c="  $1: " '/^modelo:/ { b = 1; next } /^[^ ]/ { b = 0 }
        b && index($0, c) == 1 { print substr($0, length(c) + 1); exit }' "${CONFIG}"
}

# ── Qué correr y con qué: todo validado antes de lanzar nada ─────────────────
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

MODELO_ENTRENADO=""
if [[ ${MODELA} -eq 1 && "$(de_modelo entrenar)" == "false" ]]; then
    ENTRENO="$(de_modelo run_entrenamiento)"
    ID_MI="$(de_modelo id_mi)"
    [[ -n "${ENTRENO}" && -n "${ID_MI}" ]] || fail "la corrida es de inferencia, pero la configuración no dice qué corrida entrenó la instancia. Volvé a bajar el YAML desde el frontend."
    # Dónde puede estar el modelo (BTM deja modelo.pkl; BERTopic, una carpeta):
    # en la salida de la corrida que lo entrenó, si fue acá, y si no en input/,
    # donde lo deja el scp del frontend cuando se entrenó en una PC (la carpeta de
    # BERTopic, comprimida).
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
            fail "la corrida es de inferencia con el modelo que entrenó la corrida ${ENTRENO}, pero no está en ${PROYECTO}/output/run_${ENTRENO}_modelo/ (¿se borró?). Si lo trajiste a tu PC, subilo a ${PROYECTO}/input/ como modelo_${ID_MI}.pkl (o modelo_${ID_MI}.zip si es BERTopic)."
        fi
        fail "la corrida es de inferencia con el modelo que entrenó la corrida ${ENTRENO} en una PC, y no está en ${PROYECTO}/input/: subilo con el comando que da el frontend (modelo_${ID_MI}.pkl, o modelo_${ID_MI}.zip si es BERTopic)."
    fi
fi

# ── Lanzar ───────────────────────────────────────────────────────────────────
mkdir -p "${PROYECTO}/output" "${PROYECTO}/logs"

# --parsable devuelve "id" o "id;cluster": nos quedamos con el id.
lanzar() { sbatch --parsable --output="${PROYECTO}/logs/%x-%j.out" "$@" | cut -d';' -f1; }

ZIP="${PROYECTO}/output/run_${ID}_modelo.zip"
CON_MODELO=""
[[ -n "${MODELO_ENTRENADO}" ]] && CON_MODELO=", con el modelo de ${MODELO_ENTRENADO}"

if [[ ${PREPROCESA} -eq 1 ]]; then
    PRE="$(lanzar --job-name="preproc-${ID}" "${SCRIPT_DIR}/preprocesar.sbatch" "${ID}")"
    echo "Preprocesamiento: job ${PRE} -> ${PROCESADO}"
    if [[ ${MODELA} -eq 1 ]]; then
        MOD="$(lanzar --job-name="modelo-${ID}" \
            --dependency="afterok:${PRE}" --kill-on-invalid-dep=yes \
            "${SCRIPT_DIR}/modelo.sbatch" "${ID}" "${PROCESADO}" "${MODELO_ENTRENADO}")"
        echo "Modelo:           job ${MOD}, arranca cuando el ${PRE} termine bien${CON_MODELO} -> ${ZIP}"
    fi
else
    # "" como CSV: modelo.sbatch usa el de textos.
    MOD="$(lanzar --job-name="modelo-${ID}" "${SCRIPT_DIR}/modelo.sbatch" "${ID}" "" "${MODELO_ENTRENADO}")"
    echo "Modelo: job ${MOD}${CON_MODELO} -> ${ZIP}"
fi

echo "Para ver cómo va: squeue -u ${USER}   (logs en ${PROYECTO}/logs)"
