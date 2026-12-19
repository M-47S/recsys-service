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


@ROUTER.post("")
def interact(
    request: Annotated[InteractRequest, Body()],
    broker: Annotated[Channel, Depends(get_broker)],
    exchange: Annotated[str, Depends(get_exchange)],
    routing_key: Annotated[str, Depends(get_routing_key)],
):
    body = json.dumps(request.to_dict()).encode("utf-8")
    try:
        broker.basic_publish(
            exchange=exchange,
            routing_key=routing_key,
            body=body,
            properties=BasicProperties(content_type="application/json"),
            mandatory=False,
        )
    except Exception as e:
        LOGGER.error(f"Failed to publish interact event: {e}")
        raise HTTPException(status_code=503, detail="Broker unavailable")

    return {"status": "ok"}