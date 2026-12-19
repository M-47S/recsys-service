# event_collector/main.py

from contextlib import contextmanager
from fastapi import FastAPI
import uvicorn
import logging

from .producer import CHANNEL, EXCHANGE_NAME, BIND_KEY
from .config import app_config

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)

LOGGER = logging.getLogger(__name__)

@contextmanager
def lifespan(app: FastAPI):
    
    app.state.broker = CHANNEL
    app.state.exchange = EXCHANGE_NAME
    app.state.queue = BIND_KEY
    
    yield

event_app: FastAPI = FastAPI(lifespan=lifespan)

if __name__ == "__main__":
    uvicorn.run(
        app = event_app,
        host = app_config.host,
        port = app_config.port
)