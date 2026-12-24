# recommendation_service/dependecies.py

from fastapi import Request
from redis import Redis
from qdrant_client import QdrantClient


def get_redis(request: Request) -> Redis:
    return request.app.state.redis_db


def get_qdrant(request: Request) -> QdrantClient:
    return request.app.state.qdrant_db


def get_pg(request: Request):
    return request.app.state.pg_conn