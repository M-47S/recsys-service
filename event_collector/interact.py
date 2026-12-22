# event_collector/interact.py

import json
from typing import Annotated
import logging
import threading

from fastapi import APIRouter, Body, Depends, Request
from pika import BasicProperties
from pika.channel import Channel
from pika.exceptions import (
  AMQPConnectionError,
  ChannelWrongStateError,
  StreamLostError,
)

from .producer import create_channel, EXCHANGE_NAME, BIND_KEY
from .schemas import InteractRequest

LOGGER = logging.getLogger(__name__)

ROUTER: APIRouter = APIRouter(prefix="/interact", tags=["interact"])

# один lock на процесс: 50 параллельных запросов не должны гонять реконнект
_broker_lock = threading.Lock()


def get_exchange(request: Request) -> str:
  return request.app.state.exchange


def get_routing_key(request: Request) -> str:
  return request.app.state.routing_key


def _get_broker(app_state) -> Channel:
  with _broker_lock:
      ch = getattr(app_state, "broker", None)
      if ch is not None and ch.is_open:
          return ch
      ch = create_channel()
      app_state.broker = ch
      return ch


def _drop_broker(app_state) -> None:
  with _broker_lock:
      app_state.broker = None


@ROUTER.post("")
def interact(
  payload: Annotated[InteractRequest, Body()],   
  request: Request,                              
  exchange: Annotated[str, Depends(get_exchange)],
  routing_key: Annotated[str, Depends(get_routing_key)],
):
  body = json.dumps(payload.to_dict()).encode("utf-8")
  for attempt in (1, 2):
      try:
          broker = _get_broker(request.app.state)
          broker.basic_publish(
              exchange=exchange,
              routing_key=routing_key,
              body=body,
              properties=BasicProperties(content_type="application/json"),
          )
          return 200
      except (ChannelWrongStateError, StreamLostError, AMQPConnectionError) as e:
          LOGGER.warning(f"publish failed (attempt {attempt}): {e}")
          _drop_broker(request.app.state)   
  LOGGER.error("publish failed after reconnect, returning 200 anyway")
  return 200   
