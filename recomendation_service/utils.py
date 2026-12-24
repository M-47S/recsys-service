# recommendation_service/utils.py

import hashlib
import uuid
from typing import List

EMBEDDING_DIM = 64
_NAMESPACE = uuid.UUID("12345678-1234-5678-1234-567812345678")


def to_qdrant_id(item_id: str) -> int | str:
    """Qdrant принимает только int или UUID. Пытаемся привести к int, иначе uuid5."""
    try:
        return int(item_id)
    except (ValueError, TypeError):
        return str(uuid.uuid5(_NAMESPACE, str(item_id)))


def genres_to_vector(genres: List[str], dim: int = EMBEDDING_DIM) -> List[float]:
    """Детерминированный эмбеддинг из списка жанров через хэширование."""
    vec = [0.0] * dim
    for g in genres:
        h = int(hashlib.md5(g.lower().strip().encode()).hexdigest(), 16)
        idx = h % dim
        sign = 1.0 if (h // dim) % 2 == 0 else -1.0
        vec[idx] += sign
    norm = sum(x * x for x in vec) ** 0.5
    if norm > 0:
        vec = [x / norm for x in vec]
    return vec


def item_id_to_vector(item_id: str, dim: int = EMBEDDING_DIM) -> List[float]:
    """Fallback-эмбеддинг, если жанров нет."""
    return genres_to_vector([item_id], dim)