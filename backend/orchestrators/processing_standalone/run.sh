#!/usr/bin/env bash
#
# Orquestador de una corrida puntual de preprocesamiento standalone, para el
# cluster contratado para cargas pesadas (sin Postgres, sin lib.db_manager,
# sin API ni frontend levantados). Análogo a lo que hacen main.py + su
# Dockerfile en orchestrators/processing, pero sin Docker y sin loop de
# polling: esto es un job de una sola pasada, no un daemon.
#
# Dos backends posibles para el virtualenv, elegidos con la variable de
# entorno SINGULARITY_IMAGE:
#
#   - Sin SINGULARITY_IMAGE: usa el Python del sistema del cluster vía
#     `virtualenv-3` (regla del cluster para paquetes con pip). Sirve
#     únicamente si ese Python del sistema es lo bastante nuevo para el
#     proyecto (hoy, en este cluster, es 3.4.9 y NO alcanza: el código usa
#     sintaxis de 3.9/3.10+).
#   - Con SINGULARITY_IMAGE=/ruta/a/python311.sif: arma el venv y corre todo
#     adentro de esa imagen (alternativa que sugieren las reglas del cluster
#     cuando compilar una versión propia es muy difícil). Ver README.md para
#     cómo bajar la imagen con `singularity pull`.
#
# SINGULARITY_ARGS (opcional): argumentos extra para `singularity exec`, por
# ejemplo binds adicionales ("--bind /otro/disco:/otro/disco"). Se expande
# sin comillas, así que no uses espacios dentro de un mismo bind.
#
# LOGS_DIR (opcional): dónde `lib.joblog.JobLog` escribe los `.jsonl` de la
# corrida. Default: "<esta carpeta>/logs". El default de la librería
# ("/app/logs") es de Docker y no sirve acá — ver más abajo.
#
# NOTIFICAR_A (opcional): dirección de correo. Si está, se manda un correo al
# arrancar (datos del job de SLURM + la configuración del pipeline) y otro al
# terminar (resultado, resumen de la corrida, datos de SLURM y la
# configuración), con el log de SLURM adjunto y, si terminó OK, el CSV de
# salida comprimido. Usa `sendmail` del nodo (o `mail`, sin adjuntos, si no
# hay `sendmail`); si no hay ninguno, se avisa en el log y la corrida sigue
# igual.
#
# ADJUNTO_MAX_MB (opcional, default 10): tamaño máximo del CSV de salida ya
# comprimido (.gz) para adjuntarlo al correo de fin. Si pesa más, el correo
# sólo trae la ruta. 0 = no adjuntar nunca el CSV.
#
# Este script NO crea ni instala el virtualenv por su cuenta como parte de
# una corrida normal. Según las reglas del cluster, un entorno virtual se
# arma pidiendo un trabajo interactivo (interactive -gn), nunca a mano en el
# nodo de login ni dentro de un job batch/array. Por eso hay dos modos de
# uso:
#
#   1) Setup (una sola vez, DENTRO de un trabajo interactivo):
#        interactive -gn
#        ./run.sh --setup
#        # o, con Singularity:
#        SINGULARITY_IMAGE="${HOME}/proyect/python311.sif" ./run.sh --setup
#        # con los pasos pesados (llm_process, gemma_local, gemini_api,
#        # lemmatize con stanza) y bajando de antemano los modelos a usar:
#        ./run.sh --setup --con-llm --modelos-hf "Qwen/Qwen2.5-1.5B-Instruct BSC-LT/salamandra-2b-instruct"
#
#      El setup es el único momento con salida a internet garantizada, así
#      que ahí se descarga todo lo que los pasos necesitan (modelo de spaCy,
#      diccionario de autocorrect, modelos de stanza y de HuggingFace). Las
#      corridas después trabajan sin red (HF_HUB_OFFLINE=1).
#
#   2) Corrida real (normalmente vía sbatch, pero también sirve interactivo):
#        ./run.sh --input mensajes.csv --config pipeline.yaml --output procesado.csv
#        ./run.sh --input mensajes.csv --config pipeline.yaml --output procesado.csv --batch-size 5000
#        # continuar una corrida que se cortó (tiempo límite, scancel):
#        ./run.sh --input mensajes.csv --config pipeline.yaml --output procesado.csv --reanudar
#
# También acepta por variable de entorno INPUT_CSV, CONFIG_FILE, OUTPUT_CSV,
# BATCH_SIZE y REANUDAR=1 (útil para un job de cluster que no arma una línea
# de comandos):
#   INPUT_CSV=mensajes.csv CONFIG_FILE=pipeline.yaml OUTPUT_CSV=procesado.csv ./run.sh
#
# Un flag explícito siempre pisa a la variable de entorno equivalente.
# SINGULARITY_IMAGE (si se usa) tiene que ser la MISMA en --setup y en la
# corrida real: el venv se arma con el Python de esa imagen, así que correrlo
# después con otra imagen (o sin ninguna) rompe.

set -euo pipefail

# ── Resolución de rutas ──────────────────────────────────────────────────────
# Todo relativo a la ubicación real del script (no al cwd desde donde se lo
# invoca), para que "cd algo/raro && ./run.sh" siga funcionando.
SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" &>/dev/null && pwd)"
# backend/ es dos niveles arriba de orchestrators/processing_standalone/.
BACKEND_DIR="$(cd -- "${SCRIPT_DIR}/../.." &>/dev/null && pwd)"

VENV_DIR="${SCRIPT_DIR}/.venv"
SINGULARITY_IMAGE="${SINGULARITY_IMAGE:-}"
SINGULARITY_ARGS="${SINGULARITY_ARGS:-}"
NOTIFICAR_A="${NOTIFICAR_A:-}"
ADJUNTO_MAX_MB="${ADJUNTO_MAX_MB:-10}"

# lib.joblog.JobLog escribe en $LOGS_DIR/<area>/<nombre>.jsonl, con default
# "/app/logs" (ver lib/joblog/jsonl.py) — un default pensado para el
# orquestador real, que corre en Docker con WORKDIR /app. Acá esa ruta no
# existe (y, corriendo vía Singularity, tampoco sería escribible: el
# filesystem de la imagen se monta de solo lectura). Si no viene seteada por
# variable de entorno, la mandamos a una carpeta propia del proyecto.
LOGS_DIR="${LOGS_DIR:-${SCRIPT_DIR}/logs}"

# Dónde quedan los modelos que se bajan en el setup. Dentro de esta carpeta
# (y no en ~/.cache, el default de las librerías) para que setup y corridas
# usen siempre el mismo lugar, se vea a simple vista qué hay descargado y se
# pueda borrar junto con el venv. Singularity hereda estas variables.
export HF_HOME="${HF_HOME:-${SCRIPT_DIR}/.cache/huggingface}"
export STANZA_RESOURCES_DIR="${STANZA_RESOURCES_DIR:-${SCRIPT_DIR}/.cache/stanza}"

log() {
    # Mismo estilo que main.py del orquestador real: "[YYYY-MM-DD HH:MM:SS] ...".
    printf '[%s] %s\n' "$(date '+%Y-%m-%d %H:%M:%S')" "$1"
}

fail() {
    log "error: $1"
    exit 1
}

if [[ -n "${SINGULARITY_IMAGE}" ]]; then
    [[ -f "${SINGULARITY_IMAGE}" ]] || fail "SINGULARITY_IMAGE apunta a un archivo que no existe: ${SINGULARITY_IMAGE}"
    command -v singularity >/dev/null 2>&1 || fail "SINGULARITY_IMAGE está seteada pero no se encontró el comando 'singularity' en el PATH."
fi

if [[ ! "${ADJUNTO_MAX_MB}" =~ ^[0-9]+$ ]]; then
    log "aviso: ADJUNTO_MAX_MB='${ADJUNTO_MAX_MB}' no es un número entero de MB; se usa 10."
    ADJUNTO_MAX_MB=10
fi

# ── Invocación de Python, con o sin contenedor ──────────────────────────────
# Un único punto de decisión: todo lo demás en el script llama a
# run_python(...) sin preocuparse de si hay Singularity de por medio o no.
# Nunca se activa el venv con "source .../activate" (ese script lee $PS1, que
# bajo "set -u" puede no estar definida en un contexto no interactivo) — en
# cambio se invoca directo el binario del venv.
run_python() {
    if [[ -n "${SINGULARITY_IMAGE}" ]]; then
        singularity exec ${SINGULARITY_ARGS} "${SINGULARITY_IMAGE}" "${VENV_DIR}/bin/python3" "$@"
    else
        "${VENV_DIR}/bin/python3" "$@"
    fi
}

# ── Chequeo de "trabajo interactivo" ────────────────────────────────────────
# No hay forma 100% infalible de saber si estamos en un trabajo interactivo,
# pero sí podemos descartar los dos casos que las reglas del cluster prohíben
# para instalar cosas:
#   a) correr esto directo en el nodo de login (no hay asignación de SLURM), y
#   b) correr esto dentro de un job batch/array de sbatch (no hay TTY: la
#      salida va a un archivo, no a una terminal).
# Un trabajo interactivo (salloc/srun, o el alias del cluster "interactive
# -gn") sí corre dentro de una asignación de SLURM y con una terminal
# adjunta. Aplica igual con o sin Singularity: instalar paquetes (adentro o
# afuera de un contenedor) es trabajo de setup, no de un job batch.
require_interactive_job() {
    if [[ -z "${SLURM_JOB_ID:-}" ]]; then
        fail "esto no parece correr dentro de una asignación de SLURM (no hay \$SLURM_JOB_ID). Las reglas del cluster piden armar el virtualenv desde un trabajo interactivo: corré 'interactive -gn' y después './run.sh --setup'."
    fi
    if [[ ! -t 0 ]]; then
        fail "esto no parece correr en una sesión interactiva (no hay TTY en stdin). No armes el virtualenv desde un job batch/array de sbatch: pedí 'interactive -gn' y corré './run.sh --setup' ahí adentro."
    fi
}

# ── Setup: crear el virtualenv e instalar dependencias (solo interactivo) ──
# Las descargas de datos/modelos son "best effort": si una falla (por
# ejemplo, el servidor de autocorrect caído) se avisa al final y el setup
# sigue, porque cada una sólo hace falta para los pipelines que usan ese
# paso. Lo que sí corta el setup es no poder instalar las dependencias.
SETUP_AVISOS=()

descarga_opcional() {
    local descripcion="$1"
    shift
    log "descargando: ${descripcion}"
    if "$@"; then
        log "ok: ${descripcion}"
    else
        log "aviso: falló la descarga de ${descripcion}"
        SETUP_AVISOS+=("${descripcion}")
    fi
}

run_setup() {
    require_interactive_job

    if [[ -n "${MODELOS_HF}" && ${CON_LLM} -eq 0 ]]; then
        fail "--modelos-hf necesita --con-llm (los modelos de HuggingFace se usan con transformers, que sólo se instala con --con-llm)."
    fi

    if [[ -d "${VENV_DIR}" ]]; then
        log "el virtualenv ya existe en ${VENV_DIR}, no se recrea (borralo a mano primero si querés uno limpio, por ejemplo si cambiaste de SINGULARITY_IMAGE)"
    elif [[ -n "${SINGULARITY_IMAGE}" ]]; then
        log "creando virtualenv en ${VENV_DIR} con el Python de ${SINGULARITY_IMAGE}"
        singularity exec ${SINGULARITY_ARGS} "${SINGULARITY_IMAGE}" python3 -m venv "${VENV_DIR}"
    else
        command -v virtualenv-3 >/dev/null 2>&1 \
            || fail "no se encontró 'virtualenv-3' en el PATH, y no seteaste SINGULARITY_IMAGE como alternativa. Revisá 'module avail python' o usá Singularity (ver README.md)."
        log "creando virtualenv en ${VENV_DIR} con virtualenv-3"
        virtualenv-3 "${VENV_DIR}"
    fi

    log "confirmando versión de Python del venv"
    run_python --version

    # Solo lo que necesita lib/preprocessing más lo propio de este ejecutor
    # (PyYAML). Nada de lib/db_manager ni de scraping: el cluster no levanta
    # esa infraestructura.
    log "instalando dependencias (lib/preprocessing + ejecutor standalone)"
    run_python -m pip install --quiet --upgrade pip
    run_python -m pip install --quiet -r "${BACKEND_DIR}/lib/preprocessing/requirements.txt"
    run_python -m pip install --quiet -r "${SCRIPT_DIR}/requirements.txt"

    # Modelo de spaCy para `lemmatize` con libreria "spacy". No se instala
    # con requirements.txt porque spaCy lo distribuye aparte.
    descarga_opcional "modelo de spaCy es_core_news_sm" \
        run_python -m spacy download es_core_news_sm

    # autocorrect guarda el diccionario de español adentro del paquete
    # (dentro del venv) la primera vez que se instancia; hacerlo acá evita
    # que lo intente en el job batch, donde puede no haber red.
    descarga_opcional "diccionario de autocorrect (es)" \
        run_python -c "from autocorrect import Speller; Speller(lang='es')"

    if [[ ${CON_LLM} -eq 1 ]]; then
        # torch desde el índice de sólo CPU: el de PyPI para Linux trae CUDA
        # y pesa varios GB más, y el proyecto no usa GPU.
        log "instalando torch (sólo CPU) y dependencias de LLM"
        run_python -m pip install --quiet torch --index-url https://download.pytorch.org/whl/cpu
        run_python -m pip install --quiet -r "${BACKEND_DIR}/lib/preprocessing/requirements-llm.txt"

        mkdir -p "${STANZA_RESOURCES_DIR}"
        descarga_opcional "modelo de stanza (es)" \
            run_python -c "import os, stanza; stanza.download('es', model_dir=os.environ['STANZA_RESOURCES_DIR'], processors='tokenize,mwt,pos,lemma')"

        # Gemma y otros modelos gated necesitan HF_TOKEN exportado en la
        # sesión del setup (ver .env.example en la raíz del repo).
        local modelo
        for modelo in ${MODELOS_HF}; do
            descarga_opcional "modelo de HuggingFace ${modelo}" \
                run_python -c "import sys; from huggingface_hub import snapshot_download; snapshot_download(sys.argv[1])" "${modelo}"
        done
    fi

    log "modelos y datos descargados en ${SCRIPT_DIR}/.cache y en el venv"
    if [[ ${#SETUP_AVISOS[@]} -gt 0 ]]; then
        log "setup terminado CON AVISOS. Falló la descarga de: ${SETUP_AVISOS[*]}. Los pasos que dependen de eso van a fallar en la prueba de arranque de cada corrida; se puede reintentar corriendo el setup de nuevo."
    else
        log "setup terminado OK. Ya podés lanzar corridas (por sbatch o interactivas) con --input/--config/--output."
    fi
    if [[ -n "${SINGULARITY_IMAGE}" ]]; then
        log "recordá exportar la misma SINGULARITY_IMAGE (${SINGULARITY_IMAGE}) al correr el job real."
    fi
}

# ── Correos de inicio y fin ──────────────────────────────────────────────────
# Complementan a los de SLURM (`#SBATCH --mail-type`), que sólo traen el
# asunto. Todo es best effort: si el nodo no puede mandar correo, se avisa y
# la corrida sigue — un correo nunca tiene que hacer fallar un backfill (por
# eso se llaman con "|| true", que además apaga el "set -e" adentro).
#
# Se manda con `sendmail` y no con `mail`: el `mail` del cluster (heirloom
# mailx 12.5) le pasa el mensaje a sendmail y vuelve sin esperar a que lo
# entregue. Para el correo de fin eso no alcanza: el job termina en ese mismo
# segundo, SLURM mata los procesos que le quedan y el correo nunca sale
# (el log decía "correo enviado" igual). `sendmail` recién vuelve cuando el
# mensaje ya está en la cola del MTA. Además, con `sendmail` se pueden
# adjuntar archivos armando el mensaje MIME a mano, sin depender de la
# variante de `mail` instalada (`-a` en una, `-A` en otra).

# Mensaje MIME completo por stdout: cuerpo en texto plano + un adjunto en
# base64 por cada ruta que venga después del cuerpo.
armar_mensaje_mime() {
    local asunto="$1" archivo_cuerpo="$2"
    shift 2
    local separador="preproc-$(date +%s)-$$"
    local adjunto nombre tipo

    printf 'To: %s\n' "${NOTIFICAR_A}"
    # Un encabezado sólo admite ASCII y el asunto lleva el nombre del
    # pipeline (con tildes): va codificado según RFC 2047.
    printf 'Subject: =?UTF-8?B?%s?=\n' "$(printf '%s' "${asunto}" | base64 -w0)"
    printf 'MIME-Version: 1.0\n'
    printf 'Content-Type: multipart/mixed; boundary="%s"\n\n' "${separador}"

    printf -- '--%s\n' "${separador}"
    printf 'Content-Type: text/plain; charset=UTF-8\n'
    printf 'Content-Transfer-Encoding: 8bit\n\n'
    cat "${archivo_cuerpo}"

    for adjunto in "$@"; do
        nombre="$(basename "${adjunto}")"
        case "${nombre}" in
            *.gz) tipo="application/gzip" ;;
            *) tipo="text/plain; charset=UTF-8" ;;
        esac
        printf '\n--%s\n' "${separador}"
        printf 'Content-Type: %s; name="%s"\n' "${tipo}" "${nombre}"
        printf 'Content-Transfer-Encoding: base64\n'
        printf 'Content-Disposition: attachment; filename="%s"\n\n' "${nombre}"
        base64 "${adjunto}"
    done
    printf '\n--%s--\n' "${separador}"
}

# enviar_correo ASUNTO ARCHIVO_CUERPO [ADJUNTO...]
enviar_correo() {
    local asunto="$1" archivo_cuerpo="$2"
    shift 2
    [[ -n "${NOTIFICAR_A}" ]] || return 0

    local sendmail_bin
    sendmail_bin="$(command -v sendmail || true)"
    # sendmail suele estar en /usr/sbin, que no siempre está en el PATH.
    if [[ -z "${sendmail_bin}" && -x /usr/sbin/sendmail ]]; then
        sendmail_bin=/usr/sbin/sendmail
    fi

    if [[ -n "${sendmail_bin}" ]]; then
        # -oi: una línea con sólo "." en un adjunto no corta el mensaje.
        if armar_mensaje_mime "${asunto}" "${archivo_cuerpo}" "$@" | "${sendmail_bin}" -t -oi; then
            log "correo enviado a ${NOTIFICAR_A}: ${asunto} ($# adjunto(s))"
            return 0
        fi
    elif command -v mail >/dev/null 2>&1; then
        # Respaldo sin adjuntos y sin garantía de entrega si el job termina
        # enseguida (ver arriba).
        if mail -s "${asunto}" "${NOTIFICAR_A}" < "${archivo_cuerpo}"; then
            log "correo enviado con 'mail' a ${NOTIFICAR_A}: ${asunto} (sin adjuntos: no hay sendmail en este nodo)"
            return 0
        fi
    fi
    log "aviso: no se pudo mandar el correo a ${NOTIFICAR_A} (no hay 'sendmail' ni 'mail' en este nodo, o falló el envío). La corrida sigue igual."
    return 0
}

# "12345" o "12345_28" (job de un array), para asuntos y nombres de archivo.
id_job() {
    if [[ -n "${SLURM_ARRAY_JOB_ID:-}" ]]; then
        printf '%s_%s' "${SLURM_ARRAY_JOB_ID}" "${SLURM_ARRAY_TASK_ID}"
    else
        printf '%s' "${SLURM_JOB_ID:-local}"
    fi
}

nombre_pipeline() {
    # Lectura aproximada de `pipeline.name` sin depender de Python: la
    # primera línea "name: ..." del YAML, sin comillas.
    local nombre
    nombre="$(sed -n 's/^[[:space:]]*name:[[:space:]]*//p' "${CONFIG_FILE}" | head -n 1 | tr -d "\"'\r")"
    printf '%s' "${nombre:-$(basename "${CONFIG_FILE}")}"
}

bloque_slurm() {
    echo "== SLURM =="
    if [[ -z "${SLURM_JOB_ID:-}" ]]; then
        echo "(no corre dentro de un job de SLURM)"
        return
    fi
    echo "Job:              $(id_job) (id interno ${SLURM_JOB_ID})"
    echo "Nombre del job:   ${SLURM_JOB_NAME:-?}"
    echo "Nodo:             ${SLURMD_NODENAME:-$(hostname)}"
    echo "Partición / QOS:  ${SLURM_JOB_PARTITION:-?} / ${SLURM_JOB_QOS:-?}"
    echo "CPUs por tarea:   ${SLURM_CPUS_PER_TASK:-1 (default)}"
    echo "Memoria pedida:   ${SLURM_MEM_PER_NODE:-${SLURM_MEM_PER_CPU:-?}} MB"
    if command -v squeue >/dev/null 2>&1; then
        echo "Tiempo límite:    $(squeue -h -j "${SLURM_JOB_ID}" -o '%l' 2>/dev/null || echo '?')"
    fi
    echo "Enviado desde:    ${SLURM_SUBMIT_DIR:-?}"
}

bloque_archivos() {
    echo "== Archivos =="
    echo "Entrada:   ${INPUT_CSV} ($(du -h "${INPUT_CSV}" 2>/dev/null | cut -f1))"
    echo "Config:    ${CONFIG_FILE}"
    echo "Salida:    ${OUTPUT_CSV}"
    echo "Reanudar:  $([[ ${REANUDAR} -eq 1 ]] && echo sí || echo no)"
    echo "Logs:      ${LOGS_DIR}"
}

bloque_config() {
    echo "== Configuración (${CONFIG_FILE}) =="
    tr -d '\r' < "${CONFIG_FILE}"
}

describir_codigo() {
    case "$1" in
        0) echo "corrida terminada (puede haber filas fallidas individuales)" ;;
        1) echo "configuración o argumentos inválidos" ;;
        2) echo "CSV de entrada inexistente o sin las columnas requeridas" ;;
        3) echo "error inesperado durante el procesamiento" ;;
        4) echo "algún paso del pipeline no pudo inicializarse (prueba de arranque)" ;;
        5) echo "corrida abortada: demasiados mensajes fallidos en un lote" ;;
        143) echo "cortada por SLURM (tiempo límite o scancel); se puede continuar con --reanudar" ;;
        *) echo "código no documentado" ;;
    esac
}

correo_inicio() {
    [[ -n "${NOTIFICAR_A}" ]] || return 0
    local cuerpo="${LOGS_DIR}/correo_inicio_$(id_job).txt"
    {
        echo "Arrancó la corrida de preprocesamiento standalone."
        echo
        bloque_slurm
        echo
        bloque_archivos
        echo
        bloque_config
    } > "${cuerpo}"
    enviar_correo "[preproc] inicio: $(nombre_pipeline) (job $(id_job))" "${cuerpo}"
}

# Ruta del .out de SLURM de este job (lo que dice `#SBATCH --output`), o
# nada si no se encuentra. scontrol la da ya resuelta (con %A/%a/%j
# reemplazados); si no, se prueban los nombres por default de SLURM.
ruta_log_slurm() {
    [[ -n "${SLURM_JOB_ID:-}" ]] || return 0
    local ruta=""
    if command -v scontrol >/dev/null 2>&1; then
        ruta="$(scontrol show job "${SLURM_JOB_ID}" 2>/dev/null | sed -n 's/^[[:space:]]*StdOut=//p' | head -n 1 || true)"
    fi
    if [[ -n "${ruta}" && -f "${ruta}" ]]; then
        printf '%s' "${ruta}"
        return 0
    fi
    local candidato
    for candidato in \
        "${SLURM_SUBMIT_DIR:-.}/slurm-${SLURM_ARRAY_JOB_ID:-}_${SLURM_ARRAY_TASK_ID:-}.out" \
        "${SLURM_SUBMIT_DIR:-.}/slurm-${SLURM_JOB_ID}.out"; do
        if [[ -f "${candidato}" ]]; then
            printf '%s' "${candidato}"
            return 0
        fi
    done
}

# Preparan en DIR_ADJUNTOS las copias a adjuntar (ADJUNTOS) y dejan en
# NOTAS_ADJUNTOS una línea por archivo para el cuerpo del correo, así se
# sabe qué vino y qué no (y por qué).
LOG_SLURM_MAX_BYTES=$((2 * 1024 * 1024))
LOG_SLURM_LINEAS_COLA=2000

adjuntar_log_slurm() {
    local ruta
    ruta="$(ruta_log_slurm)"
    if [[ -z "${ruta}" ]]; then
        NOTAS_ADJUNTOS+=("Log de SLURM: no se adjunta (no corre en SLURM o no se encontró el archivo de --output)")
        return 0
    fi
    # Se adjunta una copia: el original sigue abierto por SLURM.
    local destino="${DIR_ADJUNTOS}/$(basename "${ruta}")"
    if [[ $(stat -c %s "${ruta}") -gt ${LOG_SLURM_MAX_BYTES} ]]; then
        tail -n "${LOG_SLURM_LINEAS_COLA}" "${ruta}" > "${destino}"
        NOTAS_ADJUNTOS+=("Log de SLURM: adjunto, sólo las últimas ${LOG_SLURM_LINEAS_COLA} líneas (el completo pesa $(du -h "${ruta}" | cut -f1), está en ${ruta})")
    else
        cp "${ruta}" "${destino}"
        NOTAS_ADJUNTOS+=("Log de SLURM: adjunto (${ruta})")
    fi
    ADJUNTOS+=("${destino}")
}

adjuntar_salida() {
    local codigo="$1"
    if [[ ${codigo} -ne 0 ]]; then
        NOTAS_ADJUNTOS+=("CSV de salida: no se adjunta (la corrida no terminó OK)")
        return 0
    fi
    if [[ ! -f "${OUTPUT_CSV}" ]]; then
        NOTAS_ADJUNTOS+=("CSV de salida: no se adjunta (no existe ${OUTPUT_CSV})")
        return 0
    fi
    local destino="${DIR_ADJUNTOS}/$(basename "${OUTPUT_CSV}").gz"
    gzip -c "${OUTPUT_CSV}" > "${destino}"
    local tamano
    tamano="$(du -h "${destino}" | cut -f1)"
    if [[ $(stat -c %s "${destino}") -gt $((ADJUNTO_MAX_MB * 1024 * 1024)) ]]; then
        NOTAS_ADJUNTOS+=("CSV de salida: no se adjunta (comprimido pesa ${tamano}, más que ADJUNTO_MAX_MB=${ADJUNTO_MAX_MB}); bajarlo de ${OUTPUT_CSV}")
        return 0
    fi
    NOTAS_ADJUNTOS+=("CSV de salida: adjunto comprimido con gzip (${tamano})")
    ADJUNTOS+=("${destino}")
}

correo_fin() {
    [[ -n "${NOTIFICAR_A}" ]] || return 0
    local codigo="$1"
    local cuerpo="${LOGS_DIR}/correo_fin_$(id_job).txt"
    local estado="OK"
    [[ ${codigo} -eq 0 ]] || estado="ERROR ${codigo}"

    ADJUNTOS=()
    NOTAS_ADJUNTOS=()
    DIR_ADJUNTOS="$(mktemp -d)"
    adjuntar_log_slurm
    adjuntar_salida "${codigo}"

    {
        echo "Terminó la corrida de preprocesamiento standalone."
        echo "Resultado: ${estado} — $(describir_codigo "${codigo}")"
        echo
        echo "== Adjuntos =="
        printf '%s\n' ${NOTAS_ADJUNTOS[@]+"${NOTAS_ADJUNTOS[@]}"}
        echo
        echo "== Resumen =="
        if [[ -s "${RESUMEN_FILE}" ]]; then
            cat "${RESUMEN_FILE}"
        else
            echo "(main.py no llegó a escribir el resumen; revisar el log de SLURM)"
        fi
        echo
        bloque_slurm
        if [[ -n "${SLURM_JOB_ID:-}" ]] && command -v sacct >/dev/null 2>&1; then
            echo
            echo "sacct (el paso 'batch' sigue en curso: su memoria máxima recién aparece al terminar el job;"
            echo "la memoria máxima de Python está en el resumen de arriba):"
            sacct -j "${SLURM_JOB_ID}" --format=JobID,State,Elapsed,TotalCPU,MaxRSS,ReqMem,AllocCPUS 2>/dev/null || true
        fi
        echo
        bloque_archivos
        echo
        bloque_config
    } > "${cuerpo}"
    # ${arr[@]+...}: en bash 4.2 (CentOS 7) un array vacío con "set -u" da
    # "unbound variable" y corta el script.
    enviar_correo "[preproc] ${estado}: $(nombre_pipeline) (job $(id_job))" "${cuerpo}" ${ADJUNTOS[@]+"${ADJUNTOS[@]}"}
    rm -rf "${DIR_ADJUNTOS}"
}

# ── Argumentos ───────────────────────────────────────────────────────────────
# Variables de entorno como default; los flags, si se pasan, tienen prioridad.
INPUT_CSV="${INPUT_CSV:-}"
CONFIG_FILE="${CONFIG_FILE:-}"
OUTPUT_CSV="${OUTPUT_CSV:-}"
BATCH_SIZE="${BATCH_SIZE:-}"
REANUDAR="${REANUDAR:-0}"
MODELOS_HF="${MODELOS_HF:-}"
CON_LLM=0
DO_SETUP=0

while [[ $# -gt 0 ]]; do
    case "$1" in
        --setup)
            DO_SETUP=1
            shift
            ;;
        --con-llm)
            CON_LLM=1
            shift
            ;;
        --modelos-hf)
            MODELOS_HF="$2"
            shift 2
            ;;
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
        --reanudar)
            REANUDAR=1
            shift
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

if [[ ${DO_SETUP} -eq 1 ]]; then
    run_setup
    exit 0
fi

[[ ${CON_LLM} -eq 0 && -z "${MODELOS_HF}" ]] || fail "--con-llm y --modelos-hf sólo tienen sentido junto con --setup."

[[ -n "${INPUT_CSV}" ]] || fail "falta --input (o la variable de entorno INPUT_CSV): CSV de entrada."
[[ -n "${CONFIG_FILE}" ]] || fail "falta --config (o la variable de entorno CONFIG_FILE): archivo de configuración YAML."
[[ -n "${OUTPUT_CSV}" ]] || fail "falta --output (o la variable de entorno OUTPUT_CSV): ruta del CSV de salida."

# ── Validación temprana de archivos de entrada ───────────────────────────────
# Falla acá, antes de gastar tiempo, si el CSV, la config o el venv no están
# — mismo espíritu que la validación de columnas/módulo dentro del Python: un
# error accionable antes de arrancar, no a mitad de la corrida.
[[ -f "${INPUT_CSV}" ]] || fail "no se encontró el CSV de entrada: ${INPUT_CSV}"
[[ -f "${CONFIG_FILE}" ]] || fail "no se encontró el archivo de configuración: ${CONFIG_FILE}"

# Chequea que el venv esté armado, sin romperse con el caso Singularity: si
# el venv se creó con el Python de DENTRO de un contenedor, .venv/bin/python3
# es un symlink a una ruta que solo existe dentro de esa imagen (por ejemplo
# /usr/local/bin/python3.11) — no existe como archivo en el host. "-f" sigue
# el symlink y fallaría igual con el venv perfectamente sano, así que acá
# alcanza con confirmar que la entrada existe como symlink O como archivo
# regular, sin exigir que el symlink resuelva en el host.
venv_parece_armado() {
    [[ -d "${VENV_DIR}" ]] || return 1
    [[ -L "${VENV_DIR}/bin/python3" || -e "${VENV_DIR}/bin/python3" ]]
}

venv_parece_armado \
    || fail "no existe (o está incompleto) el virtualenv en ${VENV_DIR}. Corré primero, dentro de un trabajo interactivo: 'interactive -gn' y después './run.sh --setup' (con la misma SINGULARITY_IMAGE si corresponde)."

mkdir -p "${LOGS_DIR}"
RESUMEN_FILE="${LOGS_DIR}/resumen_$(id_job).txt"
rm -f "${RESUMEN_FILE}"

log "orquestador standalone de preprocesamiento arriba (input=${INPUT_CSV} config=${CONFIG_FILE} output=${OUTPUT_CSV})"
if [[ -n "${SINGULARITY_IMAGE}" ]]; then
    log "usando Singularity: ${SINGULARITY_IMAGE}"
fi

# ── Invocación del ejecutor Python ──────────────────────────────────────────
PYTHON_ARGS=(
    "--input" "${INPUT_CSV}"
    "--config" "${CONFIG_FILE}"
    "--output" "${OUTPUT_CSV}"
    "--resumen" "${RESUMEN_FILE}"
)
if [[ -n "${BATCH_SIZE}" ]]; then
    PYTHON_ARGS+=("--batch-size" "${BATCH_SIZE}")
fi
if [[ ${REANUDAR} -eq 1 ]]; then
    PYTHON_ARGS+=("--reanudar")
fi

# Las corridas no descargan nada: todo lo que hace falta se bajó en el setup.
# Si falta un modelo, la prueba de arranque de main.py lo detecta y corta con
# código 4, en vez de intentar una descarga a mitad del job.
export HF_HUB_OFFLINE=1
# torch/spaCy usan tantos hilos como núcleos vea el proceso, no los que SLURM
# le asignó: en un nodo compartido eso compite con otros jobs.
export OMP_NUM_THREADS="${OMP_NUM_THREADS:-${SLURM_CPUS_PER_TASK:-1}}"
export MKL_NUM_THREADS="${MKL_NUM_THREADS:-${OMP_NUM_THREADS}}"

correo_inicio || true

# PYTHONPATH=backend/ es lo que permite que main.py importe "lib.preprocessing"
# y "lib.joblog" como paquetes, igual que hace orchestrators/processing/main.py
# corriendo con /app (== backend/ copiado) como cwd dentro del contenedor real.
# Con Singularity, las variables de entorno del host (PYTHONPATH incluido) se
# heredan dentro del contenedor por default, así que esto funciona igual con
# o sin SINGULARITY_IMAGE.
log "arrancando ejecutor de preprocesamiento"
log "logs en ${LOGS_DIR}"
export PYTHONPATH="${BACKEND_DIR}"
export LOGS_DIR

# Cuando SLURM corta el job (tiempo límite, scancel) manda SIGTERM a todos sus
# procesos y espera unos segundos antes del SIGKILL. Sin trap, bash moriría
# ahí mismo; con el trap, espera a que termine Python y llega a mandar el
# correo de fin (código 143) antes del SIGKILL.
trap 'log "SLURM pidió cortar el job (SIGTERM)"' TERM

set +e
run_python "${SCRIPT_DIR}/main.py" "${PYTHON_ARGS[@]}"
EXIT_CODE=$?
set -e
unset PYTHONPATH

if [[ ${EXIT_CODE} -eq 0 ]]; then
    log "corrida terminada OK"
else
    log "corrida terminada con error (exit code ${EXIT_CODE}: $(describir_codigo "${EXIT_CODE}"))"
fi

correo_fin "${EXIT_CODE}" || true

# Propaga el exit code del Python: si falló, este script tiene que fallar
# visiblemente (útil para que el scheduler del cluster marque el job como
# fallido), no tragarse el error.
exit "${EXIT_CODE}"
