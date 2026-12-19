# recomendation_service/schemas.py

from pydantic import BaseModel, Field, ValidationError, field_validator

from typing import List, Optional, Literal

class RecsResponse(BaseModel):
    item_ids: List[str] = Field(default = [], 
                                description="List of recommendations for certain user", 
                                examples=[["id1", "id2"]])
    
class ItemsRequest(BaseModel):
    item_ids: List[str] = Field(description="List of items indicies - must be not empty!")
    genres: List[List[str]] = Field(default_factory=list)
    
    @field_validator("items_ids")
    @classmethod
    def check_item_ids_note(cls, v):
        if not v:  # пустой список или None
            raise ValueError("item_ids не может быть пустым, требуется хотя бы один элемент")
        return v