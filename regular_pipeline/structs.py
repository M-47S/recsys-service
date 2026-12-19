# regular_pipeline/structs.py

from typing import List, Tuple
from dataclasses import dataclass

@dataclass(frozen=True)
class ConnectionConfig:
    host: str
    port: int