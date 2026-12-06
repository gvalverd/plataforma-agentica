# Imagen única para cualquier nube (ECS/Fargate, App Runner, Cloud Run,
# Azure Container Apps, Kubernetes). La configuración llega por AGENTICA_CONFIG
# (fichero montado, o secreto/volumen) y las credenciales por la identidad del
# servicio (rol IAM, cuenta de servicio, identidad gestionada).
FROM python:3.12-slim

ARG EXTRAS="anthropic"
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 AGENTICA_CONFIG=/app/config/agentica.yaml

WORKDIR /app
COPY pyproject.toml README.md ./
COPY src ./src
RUN pip install --no-cache-dir ".[${EXTRAS}]" && useradd --create-home agentica && mkdir -p /app/datos \
    && chown agentica /app/datos
COPY ejemplos ./ejemplos
USER agentica
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=3s CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/salud')"
CMD ["sh", "-c", "agentica servir --config \"$AGENTICA_CONFIG\" --host 0.0.0.0 --port 8000"]
