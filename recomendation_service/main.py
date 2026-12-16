# recomendation_service/main.py
import logging
from contextlib import contextmanager

from fastapi import FastAPI
from redis import Redis

from .config import app_config, redis_config
from .errors import DatabaseConnectionError

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)

LOGGER = logging.getLogger(__name__)

@contextmanager
def lifespan(app: FastAPI):
    LOGGER.info("Recommendation service is starting...")
    
    LOGGER.info("[1] Connecting to Redis...")
    redis_db = Redis(
        host=redis_config.host,
        port=redis_config.port,
        db=0,
        decode_responses=True,
    )
    try:
        # Синхронный ping() без await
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
    
    LOGGER.info("[2]...")
    
    yield  
    
    redis_db.close()
    
    del redis_db


rec_app: FastAPI = FastAPI(lifespan=lifespan)