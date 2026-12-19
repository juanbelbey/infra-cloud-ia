# Imagen de prueba "tep-api:local" para practicar en k3d (no es la API real).
#   docker build -t tep-api:local simulator/dev
FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 PORT=8000
WORKDIR /app
COPY fake_api.py .
RUN useradd --uid 10001 --no-create-home api
USER 10001
EXPOSE 8000
CMD ["python", "fake_api.py"]
