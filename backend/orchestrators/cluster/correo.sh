# Correos de inicio y fin de un job, compartidos por los ejecutores standalone
# (processing_standalone/run.sh y modeling_standalone/run.sh). Se carga con
# `source` después de definir `log`; el cuerpo de cada correo lo arma cada
# ejecutor.
#
# NOTIFICAR_A (opcional): dirección de correo. Sin ella no se manda nada.
# ADJUNTO_MAX_MB (opcional, default 10): tamaño máximo, ya comprimido, de la
# salida adjunta al correo de fin. 0 = no adjuntarla nunca.
#
# Complementan a los de SLURM (`#SBATCH --mail-type`), que sólo traen el
# asunto. Todo es best effort: si el nodo no puede mandar correo, se avisa y
# la corrida sigue — un correo nunca tiene que hacer fallar un job (por eso
# se llaman con "|| true", que además apaga el "set -e" adentro).
#
# Se manda con `sendmail` y no con `mail`: el `mail` del cluster (heirloom
# mailx 12.5) le pasa el mensaje a sendmail y vuelve sin esperar a que lo
# entregue. Para el correo de fin eso no alcanza: el job termina en ese mismo
# segundo, SLURM mata los procesos que le quedan y el correo nunca sale
# (el log decía "correo enviado" igual). `sendmail` recién vuelve cuando el
# mensaje ya está en la cola del MTA. Además, con `sendmail` se pueden
# adjuntar archivos armando el mensaje MIME a mano, sin depender de la
# variante de `mail` instalada (`-a` en una, `-A` en otra).

NOTIFICAR_A="${NOTIFICAR_A:-}"
ADJUNTO_MAX_MB="${ADJUNTO_MAX_MB:-10}"
if [[ ! "${ADJUNTO_MAX_MB}" =~ ^[0-9]+$ ]]; then
    log "aviso: ADJUNTO_MAX_MB='${ADJUNTO_MAX_MB}' no es un número entero de MB; se usa 10."
    ADJUNTO_MAX_MB=10
fi

# Mensaje MIME completo por stdout: cuerpo en texto plano + un adjunto en
# base64 por cada ruta que venga después del cuerpo.
armar_mensaje_mime() {
    local asunto="$1" archivo_cuerpo="$2"
    shift 2
    local separador="correo-$(date +%s)-$$"
    local adjunto nombre tipo

    printf 'To: %s\n' "${NOTIFICAR_A}"
    # Un encabezado sólo admite ASCII y el asunto lleva nombres con tildes: va
    # codificado según RFC 2047.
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
            *.zip) tipo="application/zip" ;;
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

# bloque_sacct [NOTA]: NOTA va como segunda línea del encabezado.
bloque_sacct() {
    if [[ -n "${SLURM_JOB_ID:-}" ]] && command -v sacct >/dev/null 2>&1; then
        echo
        if [[ -n "${1:-}" ]]; then
            echo "sacct (el paso 'batch' sigue en curso: su memoria máxima recién aparece al terminar el job;"
            echo "$1):"
        else
            echo "sacct (el paso 'batch' sigue en curso: su memoria máxima recién aparece al terminar el job):"
        fi
        sacct -j "${SLURM_JOB_ID}" --format=JobID,State,Elapsed,TotalCPU,MaxRSS,ReqMem,AllocCPUS 2>/dev/null || true
    fi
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

# Los adjuntar_* dejan en DIR_ADJUNTOS las copias a adjuntar (ADJUNTOS) y en
# NOTAS_ADJUNTOS una línea por archivo para el cuerpo del correo, así se sabe
# qué vino y qué no (y por qué). Quien llama crea los tres.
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

# adjuntar_si_entra ARCHIVO DESCRIPCION RUTA_ORIGINAL [COMO]: lo suma a ADJUNTOS si
# no pasa ADJUNTO_MAX_MB; si pasa, la nota dice de dónde bajarlo. COMO completa
# la nota ("comprimido con gzip"); por defecto, "comprimido".
adjuntar_si_entra() {
    local archivo="$1" descripcion="$2" original="$3" como="${4:-comprimido}"
    local tamano
    tamano="$(du -h "${archivo}" | cut -f1)"
    if [[ $(stat -c %s "${archivo}") -gt $((ADJUNTO_MAX_MB * 1024 * 1024)) ]]; then
        NOTAS_ADJUNTOS+=("${descripcion}: no se adjunta (comprimido pesa ${tamano}, más que ADJUNTO_MAX_MB=${ADJUNTO_MAX_MB}); bajarlo de ${original}")
        return 0
    fi
    NOTAS_ADJUNTOS+=("${descripcion}: adjunto ${como} (${tamano})")
    ADJUNTOS+=("${archivo}")
}
