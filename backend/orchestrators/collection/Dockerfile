# El build context es `backend/`, no esta carpeta: la imagen necesita copiar
# también `lib/`, que queda fuera de acá.
FROM python:3.11-slim

WORKDIR /app

# Las dependencias de db_manager salen de su propio requirements.txt, para no
# repetirlas acá y que no se desincronicen.
COPY lib/db_manager/requirements.txt lib-requirements.txt
COPY orchestrators/collection/requirements.txt .
RUN pip install --no-cache-dir -r lib-requirements.txt -r requirements.txt

# Las de `lib/collectors` también salen de su propio requirements.txt, por el
# mismo motivo que las de db_manager.
COPY lib/collectors/requirements.txt lib-collectors-requirements.txt
RUN pip install --no-cache-dir -r lib-collectors-requirements.txt

COPY lib/ ./lib/
COPY orchestrators/collection/ ./

# `/app/logs` es un volumen compartido con la API, que es quien sirve los logs al
# frontend. El subdirectorio lo crea el módulo de logging en runtime y no un
# `mkdir` acá: el volumen se monta encima de esta capa y se lo llevaría puesto.

# Sin EXPOSE ni puertos: nadie le pega. Se coordina con el resto a través de la
# tabla `schedule`.
CMD ["python", "main.py"]
