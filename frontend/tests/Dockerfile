# Imagen de los tests del frontend: las mismas dependencias que la del frontend
# (requirements.txt) más pytest. El código llega montado en /frontend (ver
# docker-compose.test.yml).
FROM python:3.11-slim

COPY requirements.txt frontend-requirements.txt
COPY tests/requirements.txt tests-requirements.txt
RUN pip install --no-cache-dir -r frontend-requirements.txt -r tests-requirements.txt

WORKDIR /frontend

CMD ["pytest"]
