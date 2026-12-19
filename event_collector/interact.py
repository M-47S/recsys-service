# event_collector/interact.py

from fastapi import APIRouter, Body, Depends, Request
from typing import List, Annotated
from pika.channel import Channel

from .schemas import InteractRequest

ROUTER: APIRouter = APIRouter(prefix="/interact", tags=["interact"])

def get_broker(request: Request) -> Channel:
    return request.app.state.broker

def get_exchange(request: Request) -> str:
    return request.app.state.exchange
    
def get_queue(request: Request) -> str:
    return request.app.state.queue

@ROUTER.post("")
def interact(request: Annotated[InteractRequest, Body()],
             broker: Annotated[Channel, Depends(get_broker)],
             exchange: Annotated[str, Depends(get_exchange)],
             queue: Annotated[str, Depends(get_queue)]):
    
    broker.basic_publish(
        exchange = exchange,
        routing_key = queue,
        body = request.to_dict(),
        mandatory = True
    )