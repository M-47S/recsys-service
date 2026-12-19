# recomendation_service/config.py

from .structs import ConnectionConfig
import os

app_config = ConnectionConfig(
    host = os.getenv("RECS_HOST", "localhost"),
    port = int(os.getenv("RECS_PORT", "5001"))
)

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