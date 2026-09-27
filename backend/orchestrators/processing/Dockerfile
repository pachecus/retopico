# El build context es `backend/`, no esta carpeta: la imagen necesita copiar
# también `lib/`, que queda fuera de acá.
FROM python:3.11-slim

WORKDIR /app

# Las dependencias de db_manager salen de su propio requirements.txt, para no
# repetirlas acá y que no se desincronicen.
COPY lib/db_manager/requirements.txt lib-db-requirements.txt
COPY lib/preprocessing/requirements.txt lib-prep-requirements.txt
COPY lib/nlp_processor/requirements.txt lib-nlp-requirements.txt
COPY orchestrators/processing/requirements.txt .

# bitermplus (en lib-nlp-requirements.txt) contiene extensiones Cython/C++,
# por lo que necesita build-essential (gcc, g++, make). Se instalan, se usan
# para compilar el paquete, y se remueven en la misma capa para que la
# imagen final se mantenga liviana.
RUN apt-get update && apt-get install -y --no-install-recommends \
        build-essential \
        libgomp1 \
    && pip install --no-cache-dir \
        -r lib-db-requirements.txt \
        -r lib-prep-requirements.txt \
        -r lib-nlp-requirements.txt \
        -r requirements.txt \
    && apt-get purge -y --auto-remove build-essential \
    && rm -rf /var/lib/apt/lists/*

# Recursos de lib/preprocessing que no se instalan vía pip. El modelo de spaCy
# es obligatorio (sin él `lemmatize` con "spacy" falla); el diccionario de
# español de autocorrect se baja de gateways IPFS que a veces están caídos,
# así que si falla se avisa y el build sigue: sólo falla ese paso, al usarlo.
RUN python -m spacy download es_core_news_sm \
    && (python -c "from autocorrect import Speller; Speller(lang='es')" \
        || echo "AVISO: no se pudo bajar el diccionario de autocorrect (es)")

# Dependencias pesadas de preprocesamiento (llm_process, gemma_local,
# gemini_api y lemmatize con "stanza"). Opcionales porque suman más de 1 GB a
# la imagen: se activan con CON_LLM=1 en el .env (ver docker-compose.yml).
# torch desde el índice de sólo CPU, igual que `run.sh --setup --con-llm`: el
# de PyPI para Linux trae CUDA y pesa varios GB más.
ARG CON_LLM=0
COPY lib/preprocessing/requirements-llm.txt lib-prep-llm-requirements.txt
RUN if [ "$CON_LLM" = "1" ]; then \
        pip install --no-cache-dir torch --index-url https://download.pytorch.org/whl/cpu \
        && pip install --no-cache-dir -r lib-prep-llm-requirements.txt; \
    fi

# Los modelos de HuggingFace y de stanza no van en la imagen (pesan varios
# GB): se bajan la primera vez que un paso los usa y quedan en el volumen
# `modelos_cache` (ver docker-compose.yml), que sobrevive a los rebuilds.
ENV HF_HOME=/cache/huggingface \
    STANZA_RESOURCES_DIR=/cache/stanza


COPY lib/ ./lib/
COPY orchestrators/processing/ ./

# `/app/logs` es un volumen compartido con la API, que es quien sirve los logs al
# frontend. El subdirectorio lo crea el módulo de logging en runtime y no un
# `mkdir` acá: el volumen se monta encima de esta capa y se lo llevaría puesto.

# Sin EXPOSE ni puertos: nadie le pega. Consume la cola de la tabla `run`.
CMD ["python", "main.py"]
