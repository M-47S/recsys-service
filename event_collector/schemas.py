# event_collector/schemas.py

from pydantic import BaseModel, Field, field_validator

from typing import List, Optional, Literal

class InteractRequest(BaseModel):
    user_id: str = Field(description="Personal user_id", 
                         examples=["id7"])
    item_ids: List[str] = Field(description="List of items indicies - must be not empty!", 
                                examples=[["id1", "id2", "id4"]])
    actions: List[Literal["like", "dislike"]] = Field(description="List of actions - must be not empty!", 
                                                      examples=[["like", "dislike", "like"]])
    
    def to_dict(self):
        return {
            "user_id": self.user_id,
            "item_ids": self.item_ids,
            "actions": self.actions
        }
    
    @field_validator("user_id")
    @classmethod
    def check_user_id(cls, v):
        if not v:
            raise ValueError("user_id не может быть пустым!")
        return v

    @field_validator("items_ids")
    @classmethod
    def check_item_ids(cls, v):
        if not v:  
            raise ValueError("item_ids не может быть пустым, требуется хотя бы один элемент")
        return v
    
    @field_validator("actions", "item_ids")
    @classmethod    
    def check_actions(cls, actions, item_ids):
        standard = set(["like", "dislike"])
        
        def to_lower(string: str):
            return string.lower()
        
        if not actions:  
            raise ValueError("actions не может быть пустым, требуется хотя бы один элемент")

        actions = list(map(to_lower, actions))
        
        if set(actions) != standard:
            raise ValueError("actions может содержать только: ['like', 'dislike']")

        if len(actions) != len(item_ids):
            raise ValueError("actions и item_ids должны быть одного размер!")

        return actions

        
