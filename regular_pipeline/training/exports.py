# regular_pipeline/training/exports.py

import json
import logging
from collections import defaultdict
from typing import Dict, List

import numpy as np

LOGGER = logging.getLogger(__name__)


def export_item_similarity(als_result: Dict, redis_client, top_n: int = 10, ttl: int = 86400) -> int:
  try:
      factors = np.asarray(als_result["item_factors"], dtype=np.float32)
      items = [str(i) for i in als_result["items"]]
  except (KeyError, TypeError) as e:
      LOGGER.warning(f"[exports] als_result missing keys: {e}")
      return 0

  if len(items) < 2 or factors.shape[0] != len(items):
      return 0

  norms = np.linalg.norm(factors, axis=1)
  norms[norms == 0] = 1.0
  normed = factors / norms[:, None]
  sim = normed @ normed.T          # косинусная близость item-item

  written = 0
  pipe = redis_client.pipeline()
  for i, item_id in enumerate(items):
      scores = sim[i].copy()
      scores[i] = -np.inf          # сам себя исключаем
      top = np.argsort(-scores)[:top_n]
      pipe.set(f"similar:{item_id}", json.dumps([items[j] for j in top]), ex=ttl)
      written += 1
  pipe.execute()
  LOGGER.info(f"[exports] wrote similar:* for {written} items")
  return written


def export_user_likes(pg, redis_client, ttl: int = 86400, max_per_user: int = 20) -> int:
  try:
      with pg.cursor() as cur:
          cur.execute("SELECT user_id, item_id FROM actions WHERE action = 1")
          rows = cur.fetchall()
  except Exception as e:
      LOGGER.warning(f"[exports] likes query failed: {e}")
      return 0

  by_user: Dict[str, List[str]] = defaultdict(list)
  for user_id, item_id in rows:
      u, i = str(user_id), str(item_id)
      if i not in by_user[u]:
          by_user[u].append(i)

  pipe = redis_client.pipeline()
  for u, liked in by_user.items():
      pipe.set(f"likes:{u}", json.dumps(liked[-max_per_user:]), ex=ttl)
  pipe.execute()
  LOGGER.info(f"[exports] wrote likes:* for {len(by_user)} users")
  return len(by_user)
