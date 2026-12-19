# event_collector/schemas.py

import time

from pydantic import BaseModel, Field, field_validator, model_validator
from typing import List, Literal


class InteractRequest(BaseModel):
    user_id: str = Field(
        description="Personal user_id",
        examples=["id7"],
    )
    item_ids: List[str] = Field(
        description="List of items indices - must be not empty!",
        examples=[["id1", "id2", "id4"]],
    )
    actions: List[Literal["like", "dislike"]] = Field(
        description="List of actions - must be not empty!",
        examples=[["like", "dislike", "like"]],
    )
    timestamp: float = Field(
        default_factory=time.time,
        description="Unix timestamp of the event",
    )

    def to_dict(self) -> dict:
        return {
            "user_id": self.user_id,
            "item_ids": self.item_ids,
            "actions": self.actions,
            "timestamp": self.timestamp,
        }

    @field_validator("user_id")
    @classmethod
    def check_user_id(cls, v: str) -> str:
        if not v or not v.strip():
            raise ValueError("user_id не может быть пустым!")
        return v

    @field_validator("item_ids")
    @classmethod
    def check_item_ids(cls, v: List[str]) -> List[str]:
        if not v:
            raise ValueError("item_ids не может быть пустым, требуется хотя бы один элемент")
        return v

    @field_validator("actions")
    @classmethod
    def check_actions(cls, v: List[str]) -> List[str]:
        if not v:
            raise ValueError("actions не может быть пустым, требуется хотя бы один элемент")
        return v

    @model_validator(mode="after")
    def check_actions_match_items(self):
        if len(self.actions) != len(self.item_ids):
            raise ValueError("actions и item_ids должны быть одного размера!")
        return self