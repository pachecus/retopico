# El build context es `backend/`, no esta carpeta: la imagen necesita copiar
# también `lib/`, que queda fuera de acá.
FROM python:3.11-slim

WORKDIR /app

# Las dependencias de db_manager salen de su propio requirements.txt, para no
# repetirlas acá y que no se desincronicen.
COPY lib/db_manager/requirements.txt lib-db-requirements.txt
COPY lib/preprocessing/requirements.txt lib-prep-requirements.txt
COPY lib/nlp_processor/requirements.txt lib-nlp-requirements.txt
COPY lib/nlp_processor/requirements-bertopic.txt lib-bertopic-requirements.txt
COPY orchestrators/processing/requirements.txt .

# bitermplus (en lib-nlp-requirements.txt) contiene extensiones Cython/C++,
# por lo que necesita build-essential (gcc, g++, make). Se instalan, se usan
# para compilar el paquete, y se remueven en la misma capa para que la
# imagen final se mantenga liviana.
#
# lib-bertopic-requirements.txt trae torch desde el índice de PyTorch para CPU
# (ver ese archivo): la variante de PyPI suma varios GB de CUDA que acá no se usan.
RUN apt-get update && apt-get install -y --no-install-recommends \
        build-essential \
        libgomp1 \
    && pip install --no-cache-dir \
        -r lib-db-requirements.txt \
        -r lib-prep-requirements.txt \
        -r lib-nlp-requirements.txt \
        -r lib-bertopic-requirements.txt \
        -r requirements.txt \
    && apt-get purge -y --auto-remove build-essential \
    && rm -rf /var/lib/apt/lists/*


COPY lib/ ./lib/
COPY orchestrators/processing/ ./

# `/app/logs` es un volumen compartido con la API, que es quien sirve los logs al
# frontend. El subdirectorio lo crea el módulo de logging en runtime y no un
# `mkdir` acá: el volumen se monta encima de esta capa y se lo llevaría puesto.

# Sin EXPOSE ni puertos: nadie le pega. Consume la cola de la tabla `run`.
CMD ["python", "main.py"]
