# regular_pipeline/Dockerfile

FROM python:3.11-slim

# ─── Runtime env ──────────────────────────────────────
ENV PYTHONUNBUFFERED=1 \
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
    BROKER_PORT=5672 \
    MLFLOW_TRACKING_URI=sqlite:///mlflow/mlflow.db \
    MLFLOW_ARTIFACT_ROOT=./mlflow/artifacts \
    MLFLOW_USER=default \
    OPTUNA_STORAGE=sqlite:///optuna/optuna.db

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
        procps \
        libgomp1 \
        libglib2.0-0 \
    && rm -rf /var/lib/apt/lists/*

# Тяжёлые зависимости отдельным слоем — кэшируется
COPY requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir -r /tmp/requirements.txt \
    && rm /tmp/requirements.txt

# Копируем модуль
COPY . /app/regular_pipeline/

# Директории для MLflow / Optuna / логов
RUN mkdir -p /projectDocker/mlflow/artifacts \
             /projectDocker/optuna \
             /projectDocker/logs/regular_pipeline

HEALTHCHECK --interval=60s --timeout=5s --start-period=30s --retries=3 \
    CMD pgrep -f "regular_pipeline.main" || exit 1

CMD ["python", "-m", "regular_pipeline.main"]