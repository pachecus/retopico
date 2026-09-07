# El build context es `backend/`, no esta carpeta: la imagen necesita copiar
# también `lib/`, que queda fuera de acá.
FROM python:3.11-slim

WORKDIR /app

# Las dependencias de db_manager salen de su propio requirements.txt, para no
# repetirlas acá y que no se desincronicen.
COPY lib/db_manager/requirements.txt lib-db-requirements.txt
COPY lib/preprocessing/requirements.txt lib-prep-requirements.txt
COPY orchestrators/processing/requirements.txt .
RUN pip install --no-cache-dir \
    -r lib-db-requirements.txt \
    -r lib-prep-requirements.txt \
    -r requirements.txt

COPY lib/ ./lib/
COPY orchestrators/processing/ ./

# `/app/logs` es un volumen compartido con la API, que es quien sirve los logs al
# frontend. El subdirectorio lo crea el módulo de logging en runtime y no un
# `mkdir` acá: el volumen se monta encima de esta capa y se lo llevaría puesto.

# Sin EXPOSE ni puertos: nadie le pega. Consume la cola de la tabla `run`.
CMD ["python", "main.py"]
