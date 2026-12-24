# regular_pipeline/utils.py

import hashlib
import uuid

EMBEDDING_DIM = 64
_NAMESPACE = uuid.UUID("12345678-1234-5678-1234-567812345678")


def to_qdrant_id(item_id: str) -> int | str:
    try:
        return int(item_id)
    except (ValueError, TypeError):
        return str(uuid.uuid5(_NAMESPACE, str(item_id)))


def genres_to_vector(genres, dim: int = EMBEDDING_DIM):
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