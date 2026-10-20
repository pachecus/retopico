#!/usr/bin/env bash
#
# Carga de variables desde el .env de la raíz del repo, para los ejecutores del
# cluster. Se carga con `source` (como correo.sh); usa la función `log` del
# script que lo carga.
#
# Por qué existe: en Docker el .env lo inyecta compose, pero en el cluster nadie
# lo lee (el código Python solo mira os.environ), así que variables como
# GEMINI_API_KEY nunca llegaban al proceso. Singularity hereda el entorno del
# host, así que alcanza con exportarlas antes del `singularity exec`.
#
# No se usa `source .env`: un valor con espacios, `$` o paréntesis sin comillar
# lo rompería o se expandiría. Se parsea línea por línea, sin interpretar nada.

# cargar_env ARCHIVO
#   - Sin ARCHIVO o si no existe: avisa y sigue (no todos los modelos necesitan claves).
#   - Ignora vacías, comentarios y líneas que no sean CLAVE=valor.
#   - Acepta `export ` al inicio, finales CRLF y valores entre comillas simples o dobles.
#   - No pisa variables que ya estén en el entorno.
#   - Loguea solo los nombres cargados, nunca los valores.
cargar_env() {
    local archivo="${1:-}"
    if [[ -z "${archivo}" || ! -f "${archivo}" ]]; then
        log "aviso: no hay .env en '${archivo}'; las variables que dependan de él (ej. GEMINI_API_KEY) deben venir del entorno"
        return 0
    fi

    local linea clave valor cargadas=""
    local cantidad=0
    while IFS= read -r linea || [[ -n "${linea}" ]]; do
        linea="${linea%$'\r'}"
        # Espacios iniciales
        linea="${linea#"${linea%%[![:space:]]*}"}"
        [[ -z "${linea}" || "${linea:0:1}" == "#" ]] && continue
        linea="${linea#export }"
        [[ "${linea}" == *=* ]] || continue

        clave="${linea%%=*}"
        valor="${linea#*=}"
        # Espacios alrededor de la clave
        clave="${clave#"${clave%%[![:space:]]*}"}"
        clave="${clave%"${clave##*[![:space:]]}"}"
        [[ "${clave}" =~ ^[A-Za-z_][A-Za-z0-9_]*$ ]] || continue

        # Un par de comillas que rodee todo el valor
        if [[ ${#valor} -ge 2 ]]; then
            if [[ "${valor:0:1}" == "'" && "${valor: -1}" == "'" ]] \
                || [[ "${valor:0:1}" == '"' && "${valor: -1}" == '"' ]]; then
                valor="${valor:1:${#valor}-2}"
            fi
        fi

        # La variable ya definida (aunque sea vacía) tiene prioridad
        [[ -n "${!clave+x}" ]] && continue

        export "${clave}=${valor}"
        cargadas="${cargadas:+${cargadas}, }${clave}"
        cantidad=$((cantidad + 1))
    done < "${archivo}"

    log ".env cargado desde ${archivo}: ${cantidad} variable(s)${cargadas:+ (${cargadas})}"
}
