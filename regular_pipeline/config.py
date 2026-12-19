# regular_pipeline/config.py

import os
from .structs import ConnectionConfig

redis_config = ConnectionConfig(
    host = os.getenv("REDIS_HOST", "localhost"),
    port = int(os.getenv("REDIS_PORT", "5002"))
)

qdrant_config = ConnectionConfig(
    host = os.getenv("QDRANT_HOST", "localhost"),
    port = int(os.getenv("QDRANT_PORT", "5003"))
)

postgre_config = ConnectionConfig(
    host = os.getenv("PG_HOST", "localhost"),
    port = int(os.getenv("PG_PORT", "5004"))
)

broker_config = ConnectionConfig(
    host = os.getenv("BROKER_HOST", "localhost"),
    port = int(os.getenv("BROKER_PORT", "5005"))
)

BASIC_QUEUE = "RecSys."

mlflow_config = {
    "TRACKING_URI": os.getenv("MLFLOW_TRACKING_URI", "sqlite:///mlflow/mlflow.db"),
    "ARTIFACT_ROOT": os.getenv("MLFLOW_ARTIFACT_ROOT", "./mlflow/artifacts"),
    "USER": os.getenv("MLFLOW_USER", "default")
}

EXPS = {
    "ALS": {"name": "train_als_model", "tags": {"als_model": "implicit.als"}},
    "RANK": {"name": "train_ranker_model", "tags" : {"rank_model": "CatBoostRanker"}}
}

REGS = {
    "ALS": {"name": "ALS-model-Registry", "description" : "Registry for ALS models"},
    "RANK": {"name": "RANKER-model-Registry", "description" : "Registry for RANKER models"}
}