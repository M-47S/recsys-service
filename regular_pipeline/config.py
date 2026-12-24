# regular_pipeline/config.py

import os
from .structs import ConnectionConfig

# ─── Сервисы ──────────────────────────────────────────
redis_config = ConnectionConfig(
    host=os.getenv("REDIS_HOST", "localhost"),
    port=int(os.getenv("REDIS_PORT", "6379")),
)

qdrant_config = ConnectionConfig(
    host=os.getenv("QDRANT_HOST", "localhost"),
    port=int(os.getenv("QDRANT_PORT", "6333")),
)

postgre_config = ConnectionConfig(
    host=os.getenv("PG_HOST", "localhost"),
    port=int(os.getenv("PG_PORT", "5432")),
)

broker_config = ConnectionConfig(
    host=os.getenv("BROKER_HOST", "localhost"),
    port=int(os.getenv("BROKER_PORT", "5672")),
)

PG_USER = os.getenv("PG_USER", "postgres")
PG_PASSWORD = os.getenv("PG_PASSWORD", "postgres")
PG_DATABASE = os.getenv("PG_DATABASE", "recsys")

BASIC_QUEUE = "RecSys.interacts"

# ─── Pipeline ─────────────────────────────────────────
TRAIN_INTERVAL = 60          # секунд между циклами обучения
TOP_K = 10
RECS_POOL_SIZE = 50          # сколько item'ов кладём в Redis на пользователя
RECS_CANDIDATES = 200        # размер кандидатного пула из ALS
RECS_CACHE_TTL = 600         # секунд

# ─── ALS ──────────────────────────────────────────────
ALS_N_TRIALS = 10            # число Optuna-триалов за цикл
ALS_HOLDOUT_FRAC = 0.2       # доля позитивов, отложенных в holdout
ALS_EVAL_MAX_USERS = 500     # ограничение числа val-пользователей при оценке
ALS_DEFAULT_PARAMS = {
    "factors": 64,
    "alpha": 1.0,
    "regularization": 0.05,
    "iterations": 15,
    "hill_k": 2.0,
}

# ─── CatBoostRanker ──────────────────────────────────
RANKER_N_TRIALS = 10
RANKER_EVAL_METRIC = "NDCG:top=10"
RANKER_DEFAULT_PARAMS = {
    "iterations": 200,
    "learning_rate": 0.08,
    "depth": 5,
    "l2_leaf_reg": 3.0,
    "subsample": 0.7,
    "bootstrap_type": "Bernoulli",
    "rsm": 0.7,
}

# ─── Optuna ───────────────────────────────────────────
OPTUNA_STORAGE = "sqlite:///optuna/optuna.db"
OPTUNA_ALS_STUDY_NAME = "als_study"
OPTUNA_RANK_STUDY_NAME = "ranker_study"
OPTUNA_TIMEOUT_PER_TRIAL = 120   # секунд, «предохранитель» на один trial

# ─── MLflow ───────────────────────────────────────────
mlflow_config = {
    "TRACKING_URI": os.getenv("MLFLOW_TRACKING_URI", "sqlite:///mlflow/mlflow.db"),
    "ARTIFACT_ROOT": os.getenv("MLFLOW_ARTIFACT_ROOT", "./mlflow/artifacts"),
    "USER": os.getenv("MLFLOW_USER", "default"),
}

EXPS = {
    "ALS": {"name": "train_als_model", "tags": {"als_model": "implicit.als"}},
    "RANK": {"name": "train_ranker_model", "tags": {"rank_model": "CatBoostRanker"}},
}

REGS = {
    "ALS": {"name": "ALS-model-Registry", "description": "Registry for ALS models"},
    "RANK": {"name": "RANKER-model-Registry", "description": "Registry for RANKER models"},
}