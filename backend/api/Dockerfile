# El build context es `backend/`, no `backend/api/`: la imagen necesita
# copiar también `lib/`, que queda fuera de esta carpeta.
FROM python:3.11-slim

WORKDIR /app

# Las dependencias de db_manager salen de su propio requirements.txt, para no
# repetirlas acá y que no se desincronicen.
COPY lib/db_manager/requirements.txt lib-requirements.txt
COPY api/requirements.txt .
RUN pip install --no-cache-dir -r lib-requirements.txt -r requirements.txt

COPY lib/ ./lib/
COPY api/ ./

EXPOSE 8404

CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8404"]
