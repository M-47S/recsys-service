# regular_pipeline/Dockerfile
# Сборка (из директории модуля):
#   cd regular_pipeline
#   docker build -t recsys/regular_pipeline:latest .

FROM python:3.11-slim

# ─── Runtime env (дефолты; переопределяются через compose / -e) ─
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

# procps — для pgrep (healthcheck)
RUN apt-get update && apt-get install -y --no-install-recommends \
        procps \
    && rm -rf /var/lib/apt/lists/*

# Тяжёлые зависимости (mlflow, catboost, implicit, optuna) ставим
# отдельным слоем — кэшируется и не пересобирается при правках кода
COPY requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir -r /tmp/requirements.txt \
    && rm /tmp/requirements.txt

# Копируем содержимое модуля (включая подпапку training/) в /app/regular_pipeline/
COPY . /app/regular_pipeline/

# Директории для MLflow / Optuna / логов.
# В compose они перекрываются bind-mount'ами с хоста.
RUN mkdir -p /projectDocker/mlflow/artifacts \
             /projectDocker/optuna \
             /projectDocker/logs/regular_pipeline

# Наружу портов не открывает
HEALTHCHECK --interval=60s --timeout=5s --start-period=30s --retries=3 \
    CMD pgrep -f "regular_pipeline.main" || exit 1

CMD ["python", "-m", "regular_pipeline.main"]