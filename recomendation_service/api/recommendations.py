# recomendation_service/api/recommendations.py

from fastapi import APIRouter, Body, Depends
from typing import List
from ..schemas import RecsResponse

ROUTER: APIRouter = APIRouter(prefix="/recs", tags=["recs", "recommendations"])


@ROUTER.get("/{user_id}", response_model=RecsResponse)
async def get_recommendations(user_id: int) -> RecsResponse:
    recs: List[str] = ["example_id"]
    
    return RecsResponse(item_ids=recs)