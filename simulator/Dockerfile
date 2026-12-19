# Simulador de plantas TEP: liviano (solo httpx), sin secretos, usuario no root.
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 \
    PORT=8090 DATA_DIR=/data

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Usuario sin privilegios; /data es donde se guardan las corridas descargadas.
RUN useradd --uid 10001 --no-create-home sim \
    && mkdir -p /data && chown sim /data
COPY sim.py .
USER 10001

EXPOSE 8090

# /healthz da 200 cuando los datos cargaron (en Kubernetes mandan las probes del chart).
HEALTHCHECK --interval=5s --timeout=3s --start-period=10s --retries=10 \
  CMD ["python", "-c", "import os, urllib.request; urllib.request.urlopen('http://localhost:%s/healthz' % os.environ.get('PORT', '8090'), timeout=2)"]

CMD ["python", "sim.py"]
