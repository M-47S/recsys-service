# recommendation_service/main.py

import logging
from contextlib import asynccontextmanager

import psycopg2
import uvicorn
from fastapi import FastAPI
from qdrant_client import QdrantClient
from qdrant_client.models import Distance, VectorParams
from redis import Redis

from .config import (
    EMBEDDING_DIM,
    PG_DATABASE,
    PG_PASSWORD,
    PG_USER,
    QDRANT_ITEMS_COLLECTION,
    QDRANT_USERS_COLLECTION,
    app_config,
    postgre_config,
    qdrant_config,
    redis_config,
)
from .errors import DatabaseConnectionError
from .api import health, items, recommendations

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)

LOGGER = logging.getLogger(__name__)


def _ensure_collection(client: QdrantClient, name: str) -> None:
    if not client.collection_exists(name):
        client.create_collection(
            collection_name=name,
            vectors_config=VectorParams(size=EMBEDDING_DIM, distance=Distance.COSINE),
        )
        LOGGER.info(f"Created Qdrant collection '{name}'")


def _init_pg():
    try:
        conn = psycopg2.connect(
            host=postgre_config.host,
            port=postgre_config.port,
            user=PG_USER,
            password=PG_PASSWORD,
            dbname=PG_DATABASE,
        )
    except Exception as e:
        raise DatabaseConnectionError(
            "PostgreSQL connection failed",
            host=postgre_config.host,
            port=postgre_config.port,
            details=str(e),
        ) from e
    return conn


def _ensure_pg_tables(conn) -> None:
    with conn.cursor() as cur:
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS items (
                item_id TEXT PRIMARY KEY,
                genres TEXT[] DEFAULT '{}',
                created_at TIMESTAMPTZ DEFAULT now()
            );
            """
        )
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS actions (
                id BIGSERIAL PRIMARY KEY,
                user_id TEXT NOT NULL,
                item_id TEXT NOT NULL,
                action INTEGER NOT NULL CHECK (action IN (-1, 1)),
                ts TIMESTAMPTZ DEFAULT now(),
                UNIQUE (user_id, item_id, action)
            );
            """
        )
        cur.execute("CREATE INDEX IF NOT EXISTS idx_actions_user ON actions(user_id);")
        cur.execute("CREATE INDEX IF NOT EXISTS idx_actions_item ON actions(item_id);")
        cur.execute(
            """
            CREATE OR REPLACE VIEW mart AS
            SELECT user_id, item_id,
                   AVG(action::float) AS mean_action,
                   COUNT(*) AS views
            FROM actions
            GROUP BY user_id, item_id;
            """
        )
    conn.commit()


@asynccontextmanager
async def lifespan(app: FastAPI):
    LOGGER.info("Recommendation service is starting...")

    # [1] Redis
    LOGGER.info(f"[1] Connecting to Redis at {redis_config.host}:{redis_config.port}...")
    redis_db = Redis(
        host=redis_config.host,
        port=redis_config.port,
        db=0,
        decode_responses=True,
    )
    try:
        redis_db.ping()
    except Exception as e:
        redis_db.close()
        raise DatabaseConnectionError(
            "Проблема подключения к Redis",
            host=redis_config.host,
            port=redis_config.port,
            details=str(e),
        ) from e
    app.state.redis_db = redis_db
    LOGGER.info("Redis connected")

    # [2] Qdrant
    LOGGER.info(f"[2] Connecting to Qdrant at {qdrant_config.host}:{qdrant_config.port}...")
    qdrant_db = QdrantClient(
        host=qdrant_config.host,
        port=qdrant_config.port,
    )
    try:
        qdrant_db.get_collections()
    except Exception as e:
        raise DatabaseConnectionError(
            "Проблема подключения к Qdrant",
            host=qdrant_config.host,
            port=qdrant_config.port,
            details=str(e),
        ) from e
    app.state.qdrant_db = qdrant_db
    LOGGER.info("Qdrant connected")

    _ensure_collection(qdrant_db, QDRANT_ITEMS_COLLECTION)
    _ensure_collection(qdrant_db, QDRANT_USERS_COLLECTION)

    # [3] PostgreSQL
    LOGGER.info(f"[3] Connecting to PostgreSQL at {postgre_config.host}:{postgre_config.port}...")
    pg_conn = _init_pg()
    _ensure_pg_tables(pg_conn)
    app.state.pg_conn = pg_conn
    LOGGER.info("PostgreSQL connected")

    yield

    LOGGER.info("Recommendation service is stopping...")
    try:
        redis_db.close()
    except Exception:
        pass
    try:
        qdrant_db.close()
    except Exception:
        pass
    try:
        pg_conn.close()
    except Exception:
        pass


rec_app: FastAPI = FastAPI(lifespan=lifespan)
rec_app.include_router(health.ROUTER)
rec_app.include_router(items.ROUTER)
rec_app.include_router(recommendations.ROUTER)

if __name__ == "__main__":
    uvicorn.run(
        app=rec_app,
        host=app_config.host,
        port=app_config.port,
    )