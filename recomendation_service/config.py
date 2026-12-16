# recomendation_service/config.py

from .structs import ConnectionConfig
import os

app_config = ConnectionConfig(
    host = os.getenv("APP_HOST", "localhost"),
    port = os.getenv("APP_PORT", "5001")
)

redis_config = ConnectionConfig(
    host = os.getenv("REDIS_HOST", "localhost"),
    port = os.getenv("REDIS_PORT", "5002")
)