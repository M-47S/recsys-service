# recommendation_service/api/items.py

import logging
from typing import Annotated

from fastapi import APIRouter, Body, Depends, Request
from qdrant_client import QdrantClient
from qdrant_client.models import PointStruct
from redis import Redis

from ..config import QDRANT_ITEMS_COLLECTION
from ..dependecies import get_qdrant, get_redis
from ..schemas import ItemsRequest
from ..utils import genres_to_vector, item_id_to_vector, to_qdrant_id

LOGGER = logging.getLogger(__name__)

ROUTER: APIRouter = APIRouter(prefix="/add_items", tags=["items"])


@ROUTER.post("")
async def add_items(
    request: Request,
    items: Annotated[ItemsRequest, Body()],
    db: Annotated[Redis, Depends(get_redis)],
    qdrant_db: Annotated[QdrantClient, Depends(get_qdrant)],
):
    item_ids = items.item_ids
    genres_list = items.genres

    LOGGER.info(f"add_items: received {len(item_ids)} items")

    # 1. PostgreSQL — метаданные
    pg = request.app.state.pg_conn
    try:
        with pg.cursor() as cur:
            for i, item_id in enumerate(item_ids):
                genres = genres_list[i] if genres_list else []
                cur.execute(
                    """
                    INSERT INTO items (item_id, genres)
                    VALUES (%s, %s)
                    ON CONFLICT (item_id) DO UPDATE SET genres = EXCLUDED.genres
                    """,
                    (item_id, genres),
                )
        pg.commit()
    except Exception as e:
        LOGGER.error(f"PostgreSQL insert failed: {e}")
        pg.rollback()

    # 2. Qdrant — эмбеддинги
    points = []
    for i, item_id in enumerate(item_ids):
        genres = genres_list[i] if genres_list else []
        vec = genres_to_vector(genres) if genres else item_id_to_vector(item_id)
        points.append(
            PointStruct(
                id=to_qdrant_id(item_id),
                vector=vec,
                payload={
                    "item_id": item_id,
                    "genres": genres,
                    "source": "content",
                },
            )
        )

    if points:
        try:
            qdrant_db.upsert(
                collection_name=QDRANT_ITEMS_COLLECTION,
                points=points,
            )
            LOGGER.info(f"Qdrant: upserted {len(points)} points")
        except Exception as e:
            LOGGER.error(f"Qdrant upsert failed: {e}")

    # 3. Redis — all_items (для fallback / exploration)
    try:
        db.sadd("all_items", *item_ids)
    except Exception as e:
        LOGGER.warning(f"Redis sadd all_items failed: {e}")

    return {"status": "ok", "count": len(item_ids)}