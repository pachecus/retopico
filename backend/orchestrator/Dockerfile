# El build context es `backend/`, no `backend/orchestrator/`: la imagen necesita
# copiar también `lib/`, que queda fuera de esta carpeta.
FROM python:3.11-slim

WORKDIR /app

# Las dependencias de db_manager salen de su propio requirements.txt, para no
# repetirlas acá y que no se desincronicen.
COPY lib/db_manager/requirements.txt lib-requirements.txt
COPY orchestrator/requirements.txt .
RUN pip install --no-cache-dir -r lib-requirements.txt -r requirements.txt

COPY lib/ ./lib/
COPY orchestrator/ ./

# Sin EXPOSE ni puertos: el orquestador no recibe pedidos de nadie. Se coordina
# con el resto a través de la tabla `schedule`.
CMD ["python", "orchestrator.py"]
