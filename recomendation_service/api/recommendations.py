# recommendation_service/api/recommendations.py

import json
import logging
import random
import threading
from typing import Annotated, List

from fastapi import APIRouter, Depends
from redis import Redis

from ..config import RECS_CACHE_TTL, TOP_K, WATCHED_TTL
from ..dependecies import get_redis
from ..schemas import RecsResponse

LOGGER = logging.getLogger(__name__)

ROUTER: APIRouter = APIRouter(prefix="/recs", tags=["recs", "recommendations"])

_POOL_LOCK = threading.Lock()


def _get_cached_recs(user_id: str, db: Redis) -> List[str] | None:
  raw = db.get(f"recs:{user_id}")
  if raw is None:
      return None
  try:
      data = json.loads(raw)
  except Exception:
      return None
  if isinstance(data, dict):
      return list(data.get("item_ids", []))
  if isinstance(data, list):
      return list(data)
  return None


def _get_watched(user_id: str, db: Redis) -> set:
  try:
      return set(db.smembers(f"watched:{user_id}"))
  except Exception:
      return set()


def _add_watched(user_id: str, item_ids: List[str], db: Redis) -> None:
  if not item_ids:
      return
  try:
      db.sadd(f"watched:{user_id}", *item_ids)
      db.expire(f"watched:{user_id}", WATCHED_TTL)
  except Exception as e:
      LOGGER.warning(f"Failed to add watched for {user_id}: {e}")


def _get_popular(db: Redis) -> List[str]:
  raw = db.get("top_items")
  if raw is None:
      return []
  try:
      data = json.loads(raw)
      return data if isinstance(data, list) else []
  except Exception:
      return []


def _get_shuffled_pool(db: Redis) -> List[str]:
  n_items = 0
  try:
      n_items = db.scard("all_items")
  except Exception:
      pass

  def _read_cache() -> List[str] | None:
      raw = db.get("shuffled_pool")
      if raw is None:
          return None
      try:
          data = json.loads(raw)
          return data if isinstance(data, list) and data else None
      except Exception:
          return None

  cached_n = db.get("shuffled_pool_n")
  pool = _read_cache() if cached_n is not None and int(cached_n) == n_items else None
  if pool is not None:
      return pool

  with _POOL_LOCK:
      # double-check: пока ждали лок, соседний поток мог уже построить пул
      cached_n = db.get("shuffled_pool_n")
      pool = _read_cache() if cached_n is not None and int(cached_n) == n_items else None
      if pool is not None:
          return pool

      pool = list(db.smembers("all_items"))
      random.shuffle(pool)
      try:
          db.set("shuffled_pool", json.dumps(pool), ex=86400)
          db.set("shuffled_pool_n", str(n_items), ex=86400)
      except Exception as e:
          LOGGER.warning(f"Failed to cache shuffled pool: {e}")
      return pool


def _fallback_fill(db: Redis, seen: set, k: int) -> List[str]:
  """Добираем k элементов: сначала популярные, потом из перемешанного пула."""
  result: List[str] = []

  for item_id in _get_popular(db):
      if item_id not in seen:
          result.append(item_id)
          seen.add(item_id)
          if len(result) >= k:
              return result

  for item_id in _get_shuffled_pool(db):      # без smembers и shuffle в горячем пути
      if item_id not in seen:
          result.append(item_id)
          seen.add(item_id)
          if len(result) >= k:
              return result
  return result[:k]


def get_recs_from_db(user_id: str, db: Redis) -> List[str]:
  """Основная логика: кэш → фильтр watched → fallback."""
  watched = _get_watched(user_id, db)

  cached = _get_cached_recs(user_id, db)
  filtered: List[str] = []
  if cached:
      filtered = [i for i in cached if i not in watched]

  items = filtered[:TOP_K]

  if len(items) < TOP_K:
      seen = set(items) | watched
      extra = _fallback_fill(db, seen, TOP_K - len(items))
      items.extend(extra)

  return items[:TOP_K]


@ROUTER.get("/{user_id}", response_model=RecsResponse)
def get_recommendations(
  user_id: str,
  db: Annotated[Redis, Depends(get_redis)],
) -> RecsResponse:
  recs = get_recs_from_db(user_id, db)

  if recs:
      _add_watched(user_id, recs, db)

  return RecsResponse(item_ids=recs)
