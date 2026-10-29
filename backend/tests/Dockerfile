# Imagen de los tests. Parte de la del orquestador de procesamiento, que ya trae
# las librerías pesadas (db_manager, preprocessing, nlp_processor, evaluation), y
# le suma las de la API y pytest. Hay que construir esa imagen antes:
# `docker compose build processing_orchestrator`.
FROM uy-social-topic-modeling-processing_orchestrator:latest

COPY api/requirements.txt api-requirements.txt
# Las de los scrapers salen de sus propios archivos, como en la imagen del
# orquestador de scraping: así se prueban con las mismas versiones.
COPY orchestrators/scraping/requirements.txt scraping-requirements.txt
COPY lib/scrapers/requirements.txt scrapers-requirements.txt
COPY tests/requirements.txt tests-requirements.txt
RUN pip install --no-cache-dir -r api-requirements.txt -r scraping-requirements.txt \
        -r scrapers-requirements.txt -r tests-requirements.txt

# El código no se copia: llega montado en /backend (ver docker-compose.test.yml).
WORKDIR /backend

CMD ["pytest"]
