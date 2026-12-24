# event_collector/main.py

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
import uvicorn

from .config import app_config
from .producer import create_channel, EXCHANGE_NAME, BIND_KEY
from .interact import ROUTER as interact_router

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)

LOGGER = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    LOGGER.info("Event collector is starting...")
    channel = create_channel()
    app.state.broker = channel
    app.state.exchange = EXCHANGE_NAME
    app.state.routing_key = BIND_KEY
    LOGGER.info(f"Connected to RabbitMQ, exchange={EXCHANGE_NAME}, routing_key={BIND_KEY}")
    yield
    LOGGER.info("Event collector is stopping...")
    try:
        if channel.connection.is_open:
            channel.connection.close()
    except Exception:
        pass


event_app: FastAPI = FastAPI(lifespan=lifespan)

event_app.include_router(interact_router)


@event_app.api_route("/healthcheck", methods=["GET", "POST"])
def healthcheck():
    return True


if __name__ == "__main__":
    uvicorn.run(
        app=event_app,
        host=app_config.host,
        port=app_config.port,
    )