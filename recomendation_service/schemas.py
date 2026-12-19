# recommendation_service/schemas.py

from pydantic import BaseModel, Field, field_validator, model_validator
from typing import List


class RecsResponse(BaseModel):
    item_ids: List[str] = Field(
        default_factory=list,
        description="List of recommendations for certain user",
        examples=[["id1", "id2"]],
        max_length=10,
    )


class ItemsRequest(BaseModel):
    item_ids: List[str] = Field(
        description="List of item indices - must be not empty!",
    )
    genres: List[List[str]] = Field(
        default_factory=list,
        description="Parallel list of genre lists for each item (optional)",
    )

    @field_validator("item_ids")
    @classmethod
    def check_item_ids_not_empty(cls, v: List[str]) -> List[str]:
        if not v:
            raise ValueError("item_ids не может быть пустым, требуется хотя бы один элемент")
        return v

    @model_validator(mode="after")
    def check_genres_length(self):
        if self.genres and len(self.genres) != len(self.item_ids):
            raise ValueError("genres и item_ids должны быть одного размера!")
        return self