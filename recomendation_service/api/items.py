# recomendation_service/api/items.py

from fastapi import APIRouter, Body, Depends
from typing import List, Annotated
from redis import Redis
from ..schemas import ItemsRequest
from ..dependecies import get_redis

ROUTER: APIRouter = APIRouter(prefix="/add_items", tags=["items"])

@ROUTER.post("")
async def add_items(
    items: Annotated[ItemsRequest, Body()],
    db: Annotated[Redis, Depends(get_redis)]  
) -> None:
    item_ids = items.item_ids
    