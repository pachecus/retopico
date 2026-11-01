#!/usr/bin/env bash
#
# Corrida puntual de un modelo de tópicos en el cluster (sin base, API ni
# frontend). Hermano de orchestrators/processing_standalone/run.sh: la misma
# estructura y las mismas reglas del cluster, con otras dependencias y otro
# ejecutor. Ver README.md de esta carpeta.
#
#   1) Setup (una sola vez, DENTRO de un trabajo interactivo):
#        SINGULARITY_IMAGE="${HOME}/proyect/python311.sif" \
#        WHEELHOUSE="${HOME}/proyect/wheels/repaired" ./run.sh --setup
#
#   2) Corrida (normalmente por sbatch):
#        ./run.sh --input procesado.csv --config modelo.yaml --salida resultado/
#        ./run.sh ... --embeddings /scratch/$USER/emb_run_12 --hilos 8
#        ./run.sh ... --embeddings ~/proyect/embeddings --embeddings-compartidos
#        ./run.sh ... --modelo-entrenado resultado_anterior/modelo   # inferencia
#
# Variables de entorno:
#   SINGULARITY_IMAGE  Imagen con Python 3.11 (la misma en el setup y en la corrida).
#   SINGULARITY_ARGS   Argumentos extra para `singularity exec`. /scratch se monta
#                      solo, si existe.
#   WHEELHOUSE         Carpeta con wheels propios. Hace falta para bitermplus, que
#                      no tiene wheel para Python 3.11 y la imagen no trae
#                      compilador (ver README, "Setup").
#   HF_HOME            Caché de modelos de HuggingFace. Default: ~/proyect/hf_cache.
#                      Con el modelo ya bajado, exportar HF_HUB_OFFLINE=1.
#   LOGS_DIR           Dónde van los .jsonl. Default: <esta carpeta>/logs.
#   ENV_FILE           .env del que se cargan variables (GEMINI_API_KEY, etc.).
#                      Default: el de la raíz del repo. No pisa lo ya exportado.
#   NOTIFICAR_A        Correo al que avisar al arrancar y al terminar (ver README,
#                      "Correos"). Sin ella no se manda nada.
#   ADJUNTO_MAX_MB     Tamaño máximo del resultado (.zip) adjunto al correo de fin.
#                      Default 10; 0 = no adjuntarlo nunca.
#   INPUT_CSV, CONFIG_FILE, SALIDA_DIR, EMBEDDINGS_DIR, MODELO_ENTRENADO, HILOS
#                      Equivalentes a los flags (un flag pisa a su variable).

set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" &>/dev/null && pwd)"
BACKEND_DIR="$(cd -- "${SCRIPT_DIR}/../.." &>/dev/null && pwd)"

VENV_DIR="${SCRIPT_DIR}/.venv"
SINGULARITY_IMAGE="${SINGULARITY_IMAGE:-}"
SINGULARITY_ARGS="${SINGULARITY_ARGS:-}"
WHEELHOUSE="${WHEELHOUSE:-}"
LOGS_DIR="${LOGS_DIR:-${SCRIPT_DIR}/logs}"
# Por defecto al HOME y no al filesystem de la imagen, que es de solo lectura:
# así el modelo se baja una vez y lo reutilizan todas las corridas.
HF_HOME="${HF_HOME:-${HOME}/proyect/hf_cache}"
# .env de la raíz del repo (GEMINI_API_KEY, etc.); ver ../cluster/entorno.sh.
ENV_FILE="${ENV_FILE:-${BACKEND_DIR}/../.env}"

# Singularity monta el HOME, el directorio actual y /tmp. /scratch no, y es donde
# conviene escribir los embeddings (disco local rápido; el HOME es NFS).
if [[ -d /scratch ]]; then
    SINGULARITY_ARGS="--bind /scratch ${SINGULARITY_ARGS}"
fi

log() {
    printf '[%s] %s\n' "$(date '+%Y-%m-%d %H:%M:%S')" "$1"
}

fail() {
    log "error: $1"
    exit 1
}

# shellcheck source=../cluster/correo.sh
source "${SCRIPT_DIR}/../cluster/correo.sh"
# shellcheck source=../cluster/entorno.sh
source "${SCRIPT_DIR}/../cluster/entorno.sh"

if [[ -n "${SINGULARITY_IMAGE}" ]]; then
    [[ -f "${SINGULARITY_IMAGE}" ]] || fail "SINGULARITY_IMAGE apunta a un archivo que no existe: ${SINGULARITY_IMAGE}"
    command -v singularity >/dev/null 2>&1 || fail "SINGULARITY_IMAGE está seteada pero no se encontró 'singularity' en el PATH."
fi

run_python() {
    if [[ -n "${SINGULARITY_IMAGE}" ]]; then
        singularity exec ${SINGULARITY_ARGS} "${SINGULARITY_IMAGE}" "${VENV_DIR}/bin/python3" "$@"
    else
        "${VENV_DIR}/bin/python3" "$@"
    fi
}

# Mismas reglas que processing_standalone: instalar solo desde un trabajo
# interactivo, nunca en el login ni dentro de un job batch.
require_interactive_job() {
    if [[ -z "${SLURM_JOB_ID:-}" ]]; then
        fail "no hay \$SLURM_JOB_ID: el setup va dentro de un trabajo interactivo (srun --pty bash -l, o interactivo -gn)."
    fi
    if [[ ! -t 0 ]]; then
        fail "no hay TTY: no armes el virtualenv desde un job batch, pedí un trabajo interactivo."
    fi
}

run_setup() {
    require_interactive_job

    if [[ -d "${VENV_DIR}" ]]; then
        log "el virtualenv ya existe en ${VENV_DIR}, no se recrea (borralo a mano si querés uno limpio)"
    elif [[ -n "${SINGULARITY_IMAGE}" ]]; then
        log "creando virtualenv en ${VENV_DIR} con el Python de ${SINGULARITY_IMAGE}"
        singularity exec ${SINGULARITY_ARGS} "${SINGULARITY_IMAGE}" python3 -m venv "${VENV_DIR}"
    else
        fail "hace falta SINGULARITY_IMAGE: el Python del cluster (3.4) no alcanza para este proyecto."
    fi

    log "confirmando versión de Python del venv"
    run_python --version

    local find_links=()
    if [[ -n "${WHEELHOUSE}" ]]; then
        [[ -d "${WHEELHOUSE}" ]] || fail "WHEELHOUSE apunta a una carpeta que no existe: ${WHEELHOUSE}"
        find_links=(--find-links "${WHEELHOUSE}")
        log "usando wheels propios de ${WHEELHOUSE}"
    else
        log "aviso: sin WHEELHOUSE, bitermplus va a intentar compilarse y va a fallar si la imagen no trae gcc"
    fi

    run_python -m pip install --quiet --upgrade pip
    # requirements-bertopic.txt trae el índice de PyTorch para CPU: sin él, pip
    # instala la variante con CUDA (varios GB que sin GPU no sirven).
    log "instalando dependencias de modelos (puede tardar varios minutos)"
    # ${a[@]+"${a[@]}"} y no "${a[@]}": con set -u, bash 4.2 (el del cluster)
    # trata un array vacío como variable sin definir y corta el script.
    run_python -m pip install --quiet ${find_links[@]+"${find_links[@]}"} \
        -r "${BACKEND_DIR}/lib/nlp_processor/requirements.txt" \
        -r "${BACKEND_DIR}/lib/nlp_processor/requirements-bertopic.txt" \
        -r "${BACKEND_DIR}/lib/nlp_processor/requirements-llm.txt" \
        -r "${SCRIPT_DIR}/requirements.txt"

    log "comprobando que todo importa"
    PYTHONPATH="${BACKEND_DIR}" run_python -c "import bitermplus, bertopic, sentence_transformers, torch, gensim, google.genai, lib.nlp_processor; print('imports OK, torch', torch.__version__)"
    log "setup terminado. Recordá usar la misma SINGULARITY_IMAGE en las corridas."
}

# ── Correos de inicio y fin ──────────────────────────────────────────────────
# Lo genérico está en ../cluster/correo.sh; acá, lo que es de esta corrida.

# Un valor del bloque `modelo:` del YAML, sin Python: las claves van con dos
# espacios, como las escribe la API.
de_modelo() {
    awk -v c="  $1: " '/^modelo:/ { b = 1; next } /^[^ ]/ { b = 0 }
        b && index($0, c) == 1 { print substr($0, length(c) + 1); exit }' "${CONFIG_FILE}" | tr -d "\"'\r"
}

describir_modelo() {
    local nombre instancia tipo="entrenamiento"
    nombre="$(de_modelo nombre)"
    instancia="$(de_modelo instancia)"
    [[ "$(de_modelo entrenar)" == "false" ]] && tipo="inferencia"
    printf '%s%s (%s)' "${nombre:-$(basename "${CONFIG_FILE}")}" "${instancia:+, instancia ${instancia}}" "${tipo}"
}

bloque_archivos() {
    echo "== Archivos =="
    echo "Entrada:            ${INPUT_CSV} ($(du -h "${INPUT_CSV}" 2>/dev/null | cut -f1))"
    echo "Config:             ${CONFIG_FILE}"
    echo "Salida:             ${SALIDA_DIR}"
    echo "Embeddings:         ${EMBEDDINGS_DIR:-<salida>/embeddings}"
    if [[ -n "${MODELO_ENTRENADO}" ]]; then
        echo "Modelo entrenado:   ${MODELO_ENTRENADO}"
    fi
    echo "Logs:               ${LOGS_DIR}"
}

bloque_config() {
    echo "== Configuración (${CONFIG_FILE}) =="
    tr -d '\r' < "${CONFIG_FILE}"
}

describir_codigo() {
    case "$1" in
        0) echo "corrida terminada" ;;
        1) echo "configuración o argumentos inválidos" ;;
        2) echo "CSV de entrada inexistente o sin las columnas requeridas" ;;
        3) echo "error inesperado durante el modelo" ;;
        143) echo "cortada por SLURM (tiempo límite o scancel)" ;;
        *) echo "código no documentado" ;;
    esac
}

# Tópicos, documentos y tiempo, leídos de la salida. Solo librería estándar.
RESUMEN_PY='
import csv, json, sys
from pathlib import Path

d = Path(sys.argv[1])
m = json.loads((d / "manifest.json").read_text(encoding="utf-8"))
topicos = json.loads((d / "topics.json").read_text(encoding="utf-8"))
outliers = {t["topic_idx"] for t in topicos if t["is_outlier"]}
with (d / "assignments.csv").open(encoding="utf-8") as f:
    sin_topico = sum(1 for fila in csv.DictReader(f) if int(fila["topic_idx"]) in outliers)
docs = m.get("documentos") or 0
print(f"Tópicos:      {len(topicos) - len(outliers)}" + (" (más el grupo sin tópico)" if outliers else ""))
print(f"Documentos:   {docs}" + (f", {sin_topico} sin tópico ({100 * sin_topico / docs:.1f} %)" if docs and outliers else ""))
segundos, host = m.get("segundos", "?"), m.get("host", "?")
print(f"Tiempo:       {segundos} s en {host}")
print()
for t in topicos:
    if not t["is_outlier"]:
        print(str(t["topic_idx"]).rjust(4) + "  " + ", ".join(w for w, _ in t["keywords"][:6]))
'

resumen_salida() {
    run_python -c "${RESUMEN_PY}" "${SALIDA_DIR}" 2>/dev/null \
        || echo "(no se pudo leer la salida en ${SALIDA_DIR})"
}

correo_inicio() {
    [[ -n "${NOTIFICAR_A}" ]] || return 0
    local cuerpo="${LOGS_DIR}/correo_modelo_inicio_$(id_job).txt"
    {
        echo "Arrancó la corrida del modelo: $(describir_modelo)."
        echo
        bloque_slurm
        echo
        bloque_archivos
        echo
        bloque_config
    } > "${cuerpo}"
    enviar_correo "[modelo] inicio: $(describir_modelo) (job $(id_job))" "${cuerpo}"
}

# El mismo .zip que arma cluster/modelo.sbatch para importar, con el nombre de la
# carpeta de salida (run_<ID>_modelo.zip): se importa directo desde el correo.
adjuntar_resultado() {
    local codigo="$1"
    if [[ ${codigo} -ne 0 ]]; then
        NOTAS_ADJUNTOS+=("Resultado: no se adjunta (la corrida no terminó OK)")
        return 0
    fi
    local destino="${DIR_ADJUNTOS}/$(basename "${SALIDA_DIR}").zip"
    if ! ( cd "${SALIDA_DIR}" && run_python -m zipfile -c "${destino}" manifest.json topics.json assignments.csv ); then
        NOTAS_ADJUNTOS+=("Resultado: no se adjunta (no se pudo comprimir ${SALIDA_DIR})")
        return 0
    fi
    adjuntar_si_entra "${destino}" "Resultado para importar" "${SALIDA_DIR}"
}

correo_fin() {
    [[ -n "${NOTIFICAR_A}" ]] || return 0
    local codigo="$1"
    local cuerpo="${LOGS_DIR}/correo_modelo_fin_$(id_job).txt"
    local estado="OK"
    [[ ${codigo} -eq 0 ]] || estado="ERROR ${codigo}"

    ADJUNTOS=()
    NOTAS_ADJUNTOS=()
    DIR_ADJUNTOS="$(mktemp -d)"
    adjuntar_log_slurm
    adjuntar_resultado "${codigo}"

    {
        echo "Terminó la corrida del modelo: $(describir_modelo)."
        echo "Resultado: ${estado} — $(describir_codigo "${codigo}")"
        echo
        echo "== Adjuntos =="
        printf '%s\n' ${NOTAS_ADJUNTOS[@]+"${NOTAS_ADJUNTOS[@]}"}
        if [[ ${codigo} -eq 0 ]]; then
            echo
            echo "== Resumen =="
            resumen_salida
        fi
        echo
        bloque_slurm
        bloque_sacct
        echo
        bloque_archivos
        echo
        bloque_config
    } > "${cuerpo}"
    enviar_correo "[modelo] ${estado}: $(describir_modelo) (job $(id_job))" "${cuerpo}" ${ADJUNTOS[@]+"${ADJUNTOS[@]}"}
    rm -rf "${DIR_ADJUNTOS}"
}

INPUT_CSV="${INPUT_CSV:-}"
CONFIG_FILE="${CONFIG_FILE:-}"
SALIDA_DIR="${SALIDA_DIR:-}"
EMBEDDINGS_DIR="${EMBEDDINGS_DIR:-}"
MODELO_ENTRENADO="${MODELO_ENTRENADO:-}"
HILOS="${HILOS:-}"
COLUMNA_TEXTO=""
SOBRESCRIBIR=0
EMBEDDINGS_COMPARTIDOS=0
DO_SETUP=0

while [[ $# -gt 0 ]]; do
    case "$1" in
        --setup) DO_SETUP=1; shift ;;
        --input) INPUT_CSV="$2"; shift 2 ;;
        --config) CONFIG_FILE="$2"; shift 2 ;;
        --salida) SALIDA_DIR="$2"; shift 2 ;;
        --embeddings) EMBEDDINGS_DIR="$2"; shift 2 ;;
        --embeddings-compartidos) EMBEDDINGS_COMPARTIDOS=1; shift ;;
        --modelo-entrenado) MODELO_ENTRENADO="$2"; shift 2 ;;
        --hilos) HILOS="$2"; shift 2 ;;
        --columna-texto) COLUMNA_TEXTO="$2"; shift 2 ;;
        --sobrescribir) SOBRESCRIBIR=1; shift ;;
        -h|--help) grep '^#' "${BASH_SOURCE[0]}" | sed -e '1d' -e 's/^# \{0,1\}//'; exit 0 ;;
        *) fail "argumento desconocido: $1 (ver --help)" ;;
    esac
done

if [[ ${DO_SETUP} -eq 1 ]]; then
    run_setup
    exit 0
fi

[[ -n "${INPUT_CSV}" ]] || fail "falta --input (o INPUT_CSV): CSV con id_m y los textos preprocesados."
[[ -n "${CONFIG_FILE}" ]] || fail "falta --config (o CONFIG_FILE): YAML con el bloque 'modelo:'."
[[ -n "${SALIDA_DIR}" ]] || fail "falta --salida (o SALIDA_DIR): carpeta del resultado."
[[ -f "${INPUT_CSV}" ]] || fail "no se encontró el CSV de entrada: ${INPUT_CSV}"
[[ -f "${CONFIG_FILE}" ]] || fail "no se encontró el archivo de configuración: ${CONFIG_FILE}"

# Mismo criterio que processing_standalone: con Singularity, .venv/bin/python3 es
# un symlink que solo resuelve dentro de la imagen.
[[ -d "${VENV_DIR}" && ( -L "${VENV_DIR}/bin/python3" || -e "${VENV_DIR}/bin/python3" ) ]] \
    || fail "no existe el virtualenv en ${VENV_DIR}. Corré primero el setup dentro de un trabajo interactivo."

PYTHON_ARGS=(--input "${INPUT_CSV}" --config "${CONFIG_FILE}" --salida "${SALIDA_DIR}")
[[ -n "${EMBEDDINGS_DIR}" ]] && PYTHON_ARGS+=(--embeddings "${EMBEDDINGS_DIR}")
[[ ${EMBEDDINGS_COMPARTIDOS} -eq 1 ]] && PYTHON_ARGS+=(--embeddings-compartidos)
[[ -n "${MODELO_ENTRENADO}" ]] && PYTHON_ARGS+=(--modelo-entrenado "${MODELO_ENTRENADO}")
[[ -n "${HILOS}" ]] && PYTHON_ARGS+=(--hilos "${HILOS}")
[[ -n "${COLUMNA_TEXTO}" ]] && PYTHON_ARGS+=(--columna-texto "${COLUMNA_TEXTO}")
[[ ${SOBRESCRIBIR} -eq 1 ]] && PYTHON_ARGS+=(--sobrescribir)

log "ejecutor de modelos arriba en $(hostname) (input=${INPUT_CSV} config=${CONFIG_FILE} salida=${SALIDA_DIR})"
[[ -n "${SINGULARITY_IMAGE}" ]] && log "usando Singularity: ${SINGULARITY_IMAGE}"
log "logs en ${LOGS_DIR}; caché de HuggingFace en ${HF_HOME}"
mkdir -p "${LOGS_DIR}" "${HF_HOME}"

# Los hilos de UMAP (numba) y de las librerías numéricas, alineados con lo que
# SLURM le dio al job: sin esto pueden usar todos los núcleos del nodo y competir
# con otros trabajos.
if [[ -n "${SLURM_CPUS_PER_TASK:-}" ]]; then
    export OMP_NUM_THREADS="${OMP_NUM_THREADS:-${SLURM_CPUS_PER_TASK}}"
    export NUMBA_NUM_THREADS="${NUMBA_NUM_THREADS:-${SLURM_CPUS_PER_TASK}}"
    export MKL_NUM_THREADS="${MKL_NUM_THREADS:-${SLURM_CPUS_PER_TASK}}"
fi
export PYTHONPATH="${BACKEND_DIR}" LOGS_DIR HF_HOME TOKENIZERS_PARALLELISM=false

# Variables del .env (ej. GEMINI_API_KEY): Singularity hereda el entorno del host.
cargar_env "${ENV_FILE}"

correo_inicio || true

# Con SIGTERM (tiempo límite, scancel) SLURM espera unos segundos antes del
# SIGKILL: con el trap, bash espera a Python y llega a mandar el correo de fin.
trap 'log "SLURM pidió cortar el job (SIGTERM)"' TERM

set +e
run_python "${SCRIPT_DIR}/main.py" "${PYTHON_ARGS[@]}"
EXIT_CODE=$?
set -e

if [[ ${EXIT_CODE} -eq 0 ]]; then
    log "corrida terminada OK"
else
    log "corrida terminada con error (exit code ${EXIT_CODE}: $(describir_codigo "${EXIT_CODE}"))"
fi

correo_fin "${EXIT_CODE}" || true
exit "${EXIT_CODE}"
