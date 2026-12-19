# recomendation_service/api/recommendations.py

from fastapi import APIRouter, Body, Depends
from typing import List, Annotated
from redis import Redis
from ..schemas import RecsResponse
from ..dependecies import get_redis

ROUTER: APIRouter = APIRouter(prefix="/recs", tags=["recs", "recommendations"])

def get_recs_from_db(user_id: int, db: Redis) -> List[str]:
    pass

@ROUTER.get("/{user_id}", response_model=RecsResponse)
async def get_recommendations(
    user_id: int,
    db: Annotated[Redis, Depends(get_redis)]
) -> RecsResponse:
    recs: List[str] = get_recs_from_db
    
    return RecsResponse(item_ids=recs)