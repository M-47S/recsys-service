# event_collector/Dockerfile
# Сборка (из директории модуля):
#   cd event_collector
#   docker build -t recsys/event_collector:latest .
#
# Сборка с переопределением порта:
#   docker build -t recsys/event_collector:latest --build-arg EVENT_PORT=6000 .

FROM python:3.11-slim

# ─── Build-time args ──────────────────────────────────
ARG EVENT_PORT=5000
ARG EVENT_HOST=0.0.0.0

# ─── Runtime env (дефолты; переопределяются через compose / -e) ─
ENV PYTHONUNBUFFERED=1 \
    EVENT_HOST=${EVENT_HOST} \
    EVENT_PORT=${EVENT_PORT} \
    BROKER_HOST=localhost \
    BROKER_PORT=5672

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
        curl \
    && rm -rf /var/lib/apt/lists/*

# Зависимости ставим отдельным слоем — кэшируется
COPY requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir -r /tmp/requirements.txt \
    && rm /tmp/requirements.txt

# Копируем содержимое модуля в /app/event_collector/
# (контекст сборки = директория модуля, поэтому '.' = содержимое пакета)
COPY . /app/event_collector/

# Директория для логов (перекрывается bind-mount'ом в compose)
RUN mkdir -p /projectDocker/logs/event_collector

EXPOSE ${EVENT_PORT}

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD curl -fsS "http://localhost:${EVENT_PORT}/healthcheck" || exit 1

CMD ["python", "-m", "event_collector.main"]