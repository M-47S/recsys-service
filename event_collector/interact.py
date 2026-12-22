# event_collector/interact.py

import json
from typing import Annotated
import logging
import threading

from fastapi import APIRouter, Body, Depends, Request
from pika import BasicProperties
from pika.exceptions import (
  AMQPConnectionError,
  ChannelWrongStateError,
  StreamLostError,
)

from .producer import create_channel, EXCHANGE_NAME, BIND_KEY
from .schemas import InteractRequest

LOGGER = logging.getLogger(__name__)

ROUTER: APIRouter = APIRouter(prefix="/interact", tags=["interact"])

# свой канал у каждого threadpool-потока: гонки на канале нет как класса
_tls = threading.local()


def get_exchange(request: Request) -> str:
  return request.app.state.exchange


def get_routing_key(request: Request) -> str:
  return request.app.state.routing_key


def _get_channel():
  """Живой канал текущего потока или новый (heartbeat=0 внутри create_channel)."""
  ch = getattr(_tls, "ch", None)
  if ch is not None and ch.is_open:
      return ch
  ch = create_channel()
  _tls.ch = ch
  return ch


@ROUTER.post("")
def interact(
  payload: Annotated[InteractRequest, Body()],   # тело запроса
  request: Request,                              # настоящий Request
  exchange: Annotated[str, Depends(get_exchange)],
  routing_key: Annotated[str, Depends(get_routing_key)],
):
  body = json.dumps(payload.to_dict()).encode("utf-8")
  for attempt in (1, 2):
      try:
          ch = _get_channel()
          ch.basic_publish(
              exchange=exchange,
              routing_key=routing_key,
              body=body,
              properties=BasicProperties(content_type="application/json"),
          )
          return 200
      except (ChannelWrongStateError, StreamLostError, AMQPConnectionError) as e:
          LOGGER.warning(f"publish failed (attempt {attempt}): {e}")
          _tls.ch = None   
  LOGGER.error("publish failed after reconnect, returning 200 anyway")
  return 200   
