# recommendation_service/api/health.py

import logging
from typing import Annotated

import pika
from fastapi import APIRouter, Depends, Request
from qdrant_client import QdrantClient
from qdrant_client.models import Distance, VectorParams
from redis import Redis

from ..config import (
    BROKER_QUEUE_NAME,
    EMBEDDING_DIM,
    QDRANT_ITEMS_COLLECTION,
    QDRANT_USERS_COLLECTION,
    broker_config,
)
from ..dependecies import get_qdrant, get_redis

LOGGER = logging.getLogger(__name__)

ROUTER: APIRouter = APIRouter()


@ROUTER.api_route("/healthcheck", methods=["GET", "POST"])
def healthcheck():
    return True


def _recreate_collection(qdrant_db: QdrantClient, name: str) -> None:
    try:
        qdrant_db.delete_collection(name)
    except Exception:
        pass
    qdrant_db.create_collection(
        collection_name=name,
        vectors_config=VectorParams(size=EMBEDDING_DIM, distance=Distance.COSINE),
    )


def _purge_rabbitmq() -> None:
    try:
        conn = pika.BlockingConnection(
            pika.ConnectionParameters(
                host=broker_config.host,
                port=broker_config.port,
            )
        )
        ch = conn.channel()
        ch.queue_purge(queue=BROKER_QUEUE_NAME)
        conn.close()
        LOGGER.info(f"Purged RabbitMQ queue '{BROKER_QUEUE_NAME}'")
    except Exception as e:
        LOGGER.warning(f"Failed to purge RabbitMQ queue: {e}")


@ROUTER.api_route("/cleanup", methods=["GET", "POST"])
def cleanup(
    request: Request,
    redis_db: Annotated[Redis, Depends(get_redis)],
    qdrant_db: Annotated[QdrantClient, Depends(get_qdrant)],
):
    LOGGER.info("Cleanup started")

    # Redis
    try:
        redis_db.flushdb()
        LOGGER.info("Redis flushed")
    except Exception as e:
        LOGGER.warning(f"Redis flush failed: {e}")

    # Qdrant — пересоздаём коллекции
    for name in (QDRANT_ITEMS_COLLECTION, QDRANT_USERS_COLLECTION):
        try:
            _recreate_collection(qdrant_db, name)
            LOGGER.info(f"Qdrant collection '{name}' recreated")
        except Exception as e:
            LOGGER.warning(f"Qdrant collection '{name}' recreate failed: {e}")

    # PostgreSQL
    try:
        pg = request.app.state.pg_conn
        with pg.cursor() as cur:
            cur.execute("SET lock_timeout = '3s'")
            cur.execute("TRUNCATE actions RESTART IDENTITY")
            cur.execute("TRUNCATE items")
        pg.commit()
        LOGGER.info("PostgreSQL tables truncated (actions, items)")
    except Exception as e:
        LOGGER.warning(f"PostgreSQL truncate failed: {e}")
        try:
            pg.rollback()
        except Exception:
            pass

    # RabbitMQ
    _purge_rabbitmq()

    return True