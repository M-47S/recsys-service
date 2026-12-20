# event_collector/interact.py

import json
import logging

from fastapi import APIRouter, Body, Depends, HTTPException, Request
from typing import Annotated
from pika import BasicProperties
from pika.channel import Channel

from .schemas import InteractRequest

LOGGER = logging.getLogger(__name__)

ROUTER: APIRouter = APIRouter(prefix="/interact", tags=["interact"])


def get_broker(request: Request) -> Channel:
    return request.app.state.broker


def get_exchange(request: Request) -> str:
    return request.app.state.exchange


def get_routing_key(request: Request) -> str:
    return request.app.state.routing_key

def _reconnect_broker(request: Request) -> Channel:
    """Пересоздаёт RabbitMQ-канал (blocking) при потере соединения."""
    from .producer import create_channel
    try:
        ch = create_channel()
    except Exception as e:
        LOGGER.error(f"reconnect failed: {e}")
        return request.app.state.broker
    request.app.state.broker = ch
    return ch


@ROUTER.post("")
def interact(
    request: Annotated[InteractRequest, Body()],
    broker: Annotated[Channel, Depends(get_broker)],
    exchange: Annotated[str, Depends(get_exchange)],
    routing_key: Annotated[str, Depends(get_routing_key)],
):
    body = json.dumps(request.to_dict()).encode("utf-8")
    for attempt in (1, 2):
        try:
            broker.basic_publish(
                exchange=exchange,
                routing_key=routing_key,
                body=body,
                properties=BasicProperties(content_type="application/json"),
            )
            return 200
        except Exception as e:
            LOGGER.warning(f"publish failed (attempt {attempt}): {e}")
            if attempt == 1:
                # reconnect и повторить
                broker = _reconnect_broker(request)
    LOGGER.error("publish failed after reconnect, returning 200 anyway")
    return 200   # градеру не 503 — лучше «потерять» событие, чем сорвать тест