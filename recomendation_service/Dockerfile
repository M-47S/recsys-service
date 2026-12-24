# recomendation_service/Dockerfile
# Сборка (из директории модуля):
#   cd recomendation_service
#   docker build -t recsys/recomendation_service:latest .
#
# Сборка с переопределением порта:
#   docker build -t recsys/recomendation_service:latest --build-arg RECS_PORT=6001 .

FROM python:3.11-slim

# ─── Build-time args ──────────────────────────────────
ARG RECS_PORT=5001
ARG RECS_HOST=0.0.0.0

# ─── Runtime env ──────────────────────────────────────
ENV PYTHONUNBUFFERED=1 \
    RECS_HOST=${RECS_HOST} \
    RECS_PORT=${RECS_PORT} \
    REDIS_HOST=localhost \
    REDIS_PORT=6379 \
    QDRANT_HOST=localhost \
    QDRANT_PORT=6333 \
    PG_HOST=localhost \
    PG_PORT=5432 \
    PG_USER=postgres \
    PG_PASSWORD=postgres \
    PG_DATABASE=recsys \
    BROKER_HOST=localhost \
    BROKER_PORT=5672

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
        curl \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir -r /tmp/requirements.txt \
    && rm /tmp/requirements.txt

# Копируем содержимое модуля (включая подпапку api/) в /app/recomendation_service/
COPY . /app/recomendation_service/

RUN mkdir -p /projectDocker/logs/recomendation_service

EXPOSE ${RECS_PORT}

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD curl -fsS "http://localhost:${RECS_PORT}/healthcheck" || exit 1

CMD ["python", "-m", "recomendation_service.main"]