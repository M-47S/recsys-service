# recomendation_service/main.py
import logging
from contextlib import contextmanager
import psycopg2
from fastapi import FastAPI
import uvicorn
from redis import Redis
from qdrant_client import QdrantClient

from .config import app_config, redis_config, qdrant_config, postgre_config
from .errors import DatabaseConnectionError
from .api import items, recommendations

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)

LOGGER = logging.getLogger(__name__)

@contextmanager
def lifespan(app: FastAPI):
    LOGGER.info("Recommendation service is starting...")
    
    LOGGER.info("[1] Connecting to PostgreSQL...")
    
    LOGGER.info("[2] Connecting to Redis...")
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
            message="Проблема подключения к Redis",
            host=redis_config.host,
            port=redis_config.port,
            details=str(e),
        ) from e

    app.state.redis_db = redis_db
    
    LOGGER.info("[3] Connecting to Qdrant...")
    qdrant_db = QdrantClient(
        host = qdrant_config.host,
        port = qdrant_config.port
    )
    
    qdrant_db.ping()
    
    yield  
    
    redis_db.close()
    qdrant_db.close()
    


rec_app: FastAPI = FastAPI(lifespan=lifespan)
rec_app.include_router(items.ROUTER)
rec_app.include_router(recommendations.ROUTER)

if __name__ == "__main__":
    uvicorn.run(
        app = rec_app,
        host = app_config.host,
        port = app_config.port
)