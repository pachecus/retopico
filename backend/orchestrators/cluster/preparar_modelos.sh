#!/usr/bin/env bash
# Deja en el caché del cluster los modelos de HuggingFace que usa una corrida (el
# LLM, el de embeddings). Los nodos corren sin red, así que tienen que estar antes
# de lanzar. Se corre en el login, que tiene red pero no singularity ni un Python
# que sirva: por eso baja con curl y arma el caché a mano. Ver README.md.
#
#   bash preparar_modelos.sh <ID>                 revisa la corrida y baja lo que falte
#   bash preparar_modelos.sh --verificar <ID>     solo revisa (lo usa lanzar.sh)
#   bash preparar_modelos.sh --instalar <modelo> <carpeta>
#                                                 lleva al caché un modelo subido desde una PC
#
# Los modelos que piden aceptar una licencia (Gemma, Llama) necesitan antes
# `export HF_TOKEN=<tu token>`, de una cuenta que la haya aceptado.

set -euo pipefail

SCRIPT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" &>/dev/null && pwd)/$(basename -- "${BASH_SOURCE[0]}")"
PROYECTO="${PROYECTO:-${HOME}/proyect}"
CACHE="${PROYECTO}/hf_cache/hub"
HUB="${HF_ENDPOINT:-https://huggingface.co}"

AUTH=()
[[ -n "${HF_TOKEN:-}" ]] && AUTH=(-H "Authorization: Bearer ${HF_TOKEN}")

fail() {
    echo "error: $1" >&2
    exit 1
}

# Los ids de HuggingFace del bloque `modelo.params` del YAML que exporta la API:
# `model` (solo en el modelo LLM, y no con `proveedor: gemini`, que no es de
# HuggingFace), `model_descubrimiento` y `model_asignacion` (en LLM_DOS_MODELOS,
# cada uno según su proveedor) y `embeddings`, como texto o como mapa con
# `modelo:`. Alcanza con awk porque las claves van siempre con la misma sangría.
# Los `model*` se deciden al final porque su proveedor puede venir antes o después.
modelos_de() {
    awk '
        function valor(clave) { return substr($0, length("    " clave ": ") + 1) }
        function es_gemini(v) { v = tolower(v); gsub(/[^a-z]/, "", v); return v == "gemini" }
        /^modelo:/ { m = 1; next }
        /^[^ ]/ { m = 0 }
        m && /^  nombre: / { n = tolower($2); gsub(/[^a-z_]/, "", n); llm = (n == "llm"); dos = (n == "llm_dos_modelos") }
        m && /^  params:/ { p = 1; next }
        m && p && /^  [^ ]/ { p = 0 }
        !(m && p) { next }
        /^    [^ ]/ { e = 0 }
        llm && index($0, "    model: ") == 1 { modelo["llm"] = valor("model") }
        llm && index($0, "    proveedor: ") == 1 { gemini["llm"] = es_gemini(valor("proveedor")) }
        dos && index($0, "    model_descubrimiento: ") == 1 { modelo["desc"] = valor("model_descubrimiento") }
        dos && index($0, "    proveedor_descubrimiento: ") == 1 { gemini["desc"] = es_gemini(valor("proveedor_descubrimiento")) }
        dos && index($0, "    model_asignacion: ") == 1 { modelo["asig"] = valor("model_asignacion") }
        dos && index($0, "    proveedor_asignacion: ") == 1 { gemini["asig"] = es_gemini(valor("proveedor_asignacion")) }
        index($0, "    embeddings: ") == 1 { print substr($0, 17) }
        $0 == "    embeddings:" { e = 1 }
        e && index($0, "      modelo: ") == 1 { print substr($0, 15) }
        END {
            if (llm && !gemini["llm"]) print (("llm" in modelo) ? modelo["llm"] : "SIN-MODELO")
            if (dos && !gemini["desc"]) print (("desc" in modelo) ? modelo["desc"] : "SIN-MODELO")
            if (dos && !gemini["asig"]) print (("asig" in modelo) ? modelo["asig"] : "SIN-MODELO")
        }
    ' "$1" | tr -d "'\"\r" | awk 'NF && $1 != "null" && $1 != "~" && $1 !~ /^[.\/~]/' | sort -u
}

en_cache() {
    [[ -n "$(ls -A "${CACHE}/models--${1//\//--}/snapshots" 2>/dev/null)" ]]
}

# La versión (commit) del modelo, o nada si el Hub no contesta. Deja la respuesta
# de la API en $2. Devuelve 4 si el Hub lo niega y 3 si no se pudo consultar.
consultar() {
    local codigo
    command -v curl >/dev/null 2>&1 || return 3
    codigo="$(curl -sSL -o "$2" -w '%{http_code}' ${AUTH[@]+"${AUTH[@]}"} "${HUB}/api/models/$1" 2>/dev/null || true)"
    case "${codigo}" in
        200) grep -o '"sha": *"[0-9a-f]\{40\}"' "$2" | head -n 1 | grep -o '[0-9a-f]\{40\}' ;;
        401 | 403 | 404) return 4 ;;
        *) return 3 ;;
    esac
}

bajar() {
    local modelo="$1" destino="${CACHE}/models--${1//\//--}" info sha archivos tmp archivo codigo sin_bin=0
    info="$(mktemp)"
    sha="$(consultar "${modelo}" "${info}")" || { local rc=$?; rm -f "${info}"; return "${rc}"; }
    archivos="$(grep -o '"rfilename": *"[^"]*"' "${info}" | sed 's/.*: *"\(.*\)"/\1/')"
    # De un modelo con licencia el Hub da la lista de archivos, pero no los archivos.
    if grep -q '"gated": *"' "${info}" && [[ -z "${HF_TOKEN:-}" ]]; then
        rm -f "${info}"
        return 4
    fi
    rm -f "${info}"
    [[ -n "${sha}" && -n "${archivos}" ]] || return 3
    # Con los pesos en safetensors, los .bin son los mismos pesos otra vez.
    grep -Eq '(^|/)model[^/]*\.safetensors$' <<<"${archivos}" && sin_bin=1

    # En una carpeta aparte hasta terminar: `en_cache` no ve una bajada a medias.
    tmp="${destino}/.bajando-${sha}"
    while IFS= read -r archivo; do
        case "${archivo}" in
            # Otros formatos de los mismos pesos, que acá no se usan.
            .gitattributes | *.md | onnx/* | openvino/* | *.onnx | *.h5 | *.ot | *.msgpack | *.tflite | *.gguf) continue ;;
            pytorch_model*.bin) [[ ${sin_bin} -eq 1 ]] && continue ;;
        esac
        [[ -f "${tmp}/${archivo}" ]] && continue
        echo "    ${archivo}"
        mkdir -p "$(dirname "${tmp}/${archivo}")"
        codigo="$(curl -fL -# --retry 3 -C - ${AUTH[@]+"${AUTH[@]}"} -w '%{http_code}' \
            -o "${tmp}/${archivo}.parcial" "${HUB}/${modelo}/resolve/${sha}/${archivo}")" || {
            # Con token pero sin la licencia aceptada, o con un token vencido.
            [[ "${codigo}" == 401 || "${codigo}" == 403 ]] && return 4
            return 3
        }
        mv "${tmp}/${archivo}.parcial" "${tmp}/${archivo}"
    done <<<"${archivos}"

    activar "${destino}" "${tmp}" "${sha}"
}

# El formato mínimo que `transformers` resuelve sin red: refs/main dice qué
# versión usar y snapshots/<versión>/ tiene los archivos.
activar() {
    mkdir -p "$1/snapshots" "$1/refs"
    rm -rf "$1/snapshots/$3"
    mv "$2" "$1/snapshots/$3"
    printf '%s' "$3" >"$1/refs/main"
}

desde_pc() {
    local carpeta="${1//\//--}"
    cat <<EOF
    Se puede llevar desde tu PC. Con el .venv del proyecto:
      python -c "from huggingface_hub import snapshot_download; snapshot_download('$1', local_dir=r'${carpeta}')"
      scp -P 10022 -r ${carpeta} ${USER:-<tu_usuario>}@cluster.uy:proyect/input/
    Y después, acá en el cluster:
      bash ${SCRIPT} --instalar $1 ~/proyect/input/${carpeta}
EOF
}

if [[ "${1:-}" == "--instalar" ]]; then
    [[ $# -eq 3 ]] || fail "uso: bash preparar_modelos.sh --instalar <modelo> <carpeta>"
    MODELO="$2"
    CARPETA="${3%/}"
    [[ -f "${CARPETA}/config.json" ]] || fail "${CARPETA} no tiene config.json: no parece la carpeta de un modelo."
    INFO="$(mktemp)"
    # Sin red no se sabe la versión: cualquier nombre sirve mientras refs/main diga el mismo.
    SHA="$(consultar "${MODELO}" "${INFO}" || true)"
    rm -f "${INFO}"
    rm -rf "${CARPETA}/.cache"
    activar "${CACHE}/models--${MODELO//\//--}" "${CARPETA}" "${SHA:-0000000000000000000000000000000000000000}"
    echo "ok       ${MODELO} quedó en el caché"
    exit 0
fi

VERIFICAR=0
if [[ "${1:-}" == "--verificar" ]]; then
    VERIFICAR=1
    shift
fi
[[ $# -eq 1 && "$1" =~ ^[0-9]+$ ]] || fail "uso: bash preparar_modelos.sh [--verificar] <ID de la corrida>"
ID="$1"
CONFIG="${PROYECTO}/input/run_${ID}_config.yaml"
[[ -f "${CONFIG}" ]] || fail "no está ${CONFIG}: subilo con el comando que da el frontend."

MODELOS="$(modelos_de "${CONFIG}")"
if [[ -z "${MODELOS}" ]]; then
    [[ ${VERIFICAR} -eq 1 ]] || echo "La corrida ${ID} no usa modelos de HuggingFace: no hay nada que preparar."
    exit 0
fi

FALTAN=0
while IFS= read -r MODELO; do
    if [[ "${MODELO}" == "SIN-MODELO" ]]; then
        fail "la configuración es de un modelo LLM pero no dice qué modelo usar ('model', o 'model_descubrimiento' y 'model_asignacion' en LLM_DOS_MODELOS, en los parámetros de la instancia)."
    elif en_cache "${MODELO}"; then
        [[ ${VERIFICAR} -eq 1 ]] || echo "ok       ${MODELO} ya está en el caché"
    elif [[ ${VERIFICAR} -eq 1 ]]; then
        echo "falta    ${MODELO}"
        FALTAN=1
    else
        echo "bajando  ${MODELO}"
        RC=0
        bajar "${MODELO}" || RC=$?
        case "${RC}" in
            0) echo "ok       ${MODELO} quedó en el caché" ;;
            4)
                FALTAN=1
                echo "no se pudo: el Hub no da acceso a ${MODELO}. Revisá que el id esté bien escrito;"
                echo "    si pide aceptar una licencia (Gemma, Llama), aceptala en su página,"
                echo "    corré 'export HF_TOKEN=<tu token>' y volvé a correr este comando."
                ;;
            *)
                FALTAN=1
                echo "no se pudo bajar ${MODELO} desde acá (sin red, o se cortó: volver a correrlo retoma)."
                desde_pc "${MODELO}"
                ;;
        esac
    fi
done <<<"${MODELOS}"

exit "${FALTAN}"
