# event_collector/config.py

import os
from .structs import ConnectionConfig

app_config = ConnectionConfig(
    host = os.getenv("EVENT_HOST", "localhost"),
    port = int(os.getenv("EVENT_PORT", "5000"))
)

broker_config = ConnectionConfig(
    host = os.getenv("BROKER_HOST", "localhost"),
    port = int(os.getenv("BROKER_PORT", "5005"))
)