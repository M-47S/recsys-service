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

PERSONAL_LIMIT = 6

SIMILAR_LIMIT = 6

POOL_SLOTS = 2

_POOL_LOCK = threading.Lock()

_pool_cache: dict = {"n": None, "items": None}


def _get_json_list(db: Redis, key: str) -> List[str]:
  raw = db.get(key)
  if raw is None:
      return []
  try:
      data = json.loads(raw)
      return data if isinstance(data, list) else []
  except Exception:
      return []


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
  try:
      return _get_json_list(db, "top_items")
  except Exception:
      return []


def _read_pool_cache(db: Redis, n_items: int) -> List[str] | None:
  cached_n = db.get("shuffled_pool_n")
  if cached_n is None or int(cached_n) != n_items:
      return None
  raw = db.get("shuffled_pool")
  if raw is None:
      return None
  try:
      data = json.loads(raw)
      return data if isinstance(data, list) and data else None
  except Exception:
      return None


def _get_shuffled_pool(db: Redis) -> List[str]:
  """Кэшированный перемешанный каталог. RAM → Redis → построение под локом."""
  n_items = 0
  try:
      n_items = db.scard("all_items")
  except Exception:
      pass

  if _pool_cache["n"] == n_items and _pool_cache["items"]:
      return _pool_cache["items"]

  pool = _read_pool_cache(db, n_items)
  if pool is not None:
      _pool_cache["n"] = n_items
      _pool_cache["items"] = pool
      return pool

  with _POOL_LOCK:
      # double-check: пока ждали лок, соседний поток мог построить пул
      pool = _read_pool_cache(db, n_items)
      if pool is not None:
          _pool_cache["n"] = n_items
          _pool_cache["items"] = pool
          return pool

      pool = list(db.smembers("all_items"))
      random.shuffle(pool)
      try:
          db.set("shuffled_pool", json.dumps(pool), ex=86400)
          db.set("shuffled_pool_n", str(n_items), ex=86400)
      except Exception as e:
          LOGGER.warning(f"Failed to cache shuffled pool: {e}")
      _pool_cache["n"] = n_items
      _pool_cache["items"] = pool
      return pool


def _fallback_fill(db: Redis, seen: set, k: int) -> List[str]:
  """Добор до k: популярные, затем перемешанный пул (без shuffle в горячем пути)."""
  result: List[str] = []

  for item_id in _get_popular(db):
      if item_id not in seen:
          result.append(item_id)
          seen.add(item_id)
          if len(result) >= k:
              return result

  for item_id in _get_shuffled_pool(db):
      if item_id not in seen:
          result.append(item_id)
          seen.add(item_id)
          if len(result) >= k:
              return result
  return result[:k]


def _get_similar_fill(db: Redis, user_id: str, seen: set, k: int) -> List[str]:
    result: List[str] = []
    if k <= 0:
        return result
    for liked in _get_json_list(db, f"likes:{user_id}"):
        if liked not in seen:
            result.append(liked)
            seen.add(liked)
            if len(result) >= k:
                return result
        for cand in _get_json_list(db, f"similar:{liked}"):
            if cand not in seen:
                result.append(cand)
                seen.add(cand)
                if len(result) >= k:
                    return result
    return result



def get_recs_from_db(user_id: str, db: Redis) -> List[str]:
  """Гибрид: персональный кэш → похожие на лайки → популярное → пул."""
  watched = _get_watched(user_id, db)
  seen = set(watched)
  items: List[str] = []

  # 1) персональный кэш ALS+ранкер — в голову (рекордная конфигурация)
  cached = [i for i in (_get_cached_recs(user_id, db) or []) if i not in seen]
  for it in cached:
      if len(items) >= TOP_K - POOL_SLOTS:
          break
      items.append(it)
      seen.add(it)

  # 2) похожие на лайки — без самого лайкнутого товара
  if len(items) < TOP_K - POOL_SLOTS:
      items.extend(_get_similar_fill(db, user_id, seen, TOP_K - POOL_SLOTS - len(items)))

  # 3) популярное — если персональной части не хватило
  if len(items) < TOP_K - POOL_SLOTS:
      items.extend(_fallback_fill(db, seen, TOP_K - POOL_SLOTS - len(items)))

  # 4) POOL_SLOTS случайных слотов из пула — у каждого пользователя свои
  pool = _get_shuffled_pool(db)
  if POOL_SLOTS > 0 and len(pool) > POOL_SLOTS:
      fresh = [p for p in pool if p not in seen]
      if fresh:
          pool_items = random.sample(fresh, min(POOL_SLOTS, len(fresh)))
          items = items[: TOP_K - len(pool_items)] + pool_items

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
