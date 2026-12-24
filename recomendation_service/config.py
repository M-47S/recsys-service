# recommendation_service/config.py

import os
from .structs import ConnectionConfig

app_config = ConnectionConfig(
    host=os.getenv("RECS_HOST", "0.0.0.0"),
    port=int(os.getenv("RECS_PORT", "5001")),
)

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

TOP_K = 10
RECS_CACHE_TTL = 60       # секунд
WATCHED_TTL = 3600        # секунд
EMBEDDING_DIM = 64
QDRANT_ITEMS_COLLECTION = "items"
QDRANT_USERS_COLLECTION = "users"
BROKER_QUEUE_NAME = "RecSys.interacts"