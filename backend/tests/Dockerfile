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
# Las de lib/scrapers (py3langid) van aparte y sin dependencias: py3langid 0.4.0
# declara numpy>=2.0, y la API y lib/nlp_processor fijan numpy==1.26.4. Juntas, pip
# no resuelve. Así queda el numpy de la imagen base, el mismo con el que corren la
# API y el orquestador de procesamiento; py3langid funciona igual con él.
RUN pip install --no-cache-dir -r api-requirements.txt -r scraping-requirements.txt \
        -r tests-requirements.txt \
    && pip install --no-cache-dir --no-deps -r scrapers-requirements.txt

# El código no se copia: llega montado en /backend (ver docker-compose.test.yml).
WORKDIR /backend

CMD ["pytest"]
