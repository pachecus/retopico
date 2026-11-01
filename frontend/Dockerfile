FROM python:3.11-slim

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

EXPOSE 8808

# Sin auto-abrir el navegador ni telemetría: corre headless en un contenedor.
ENV STREAMLIT_BROWSER_GATHER_USAGE_STATS=false
ENV STREAMLIT_SERVER_HEADLESS=true
# En MB: el TAR con los resultados de una grilla entera pasa los 200 por defecto.
ENV STREAMLIT_SERVER_MAX_UPLOAD_SIZE=2048

CMD ["streamlit", "run", "app.py", "--server.port=8808", "--server.address=0.0.0.0"]
