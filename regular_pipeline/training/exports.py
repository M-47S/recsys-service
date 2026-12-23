# regular_pipeline/training/exports.py

import json
import logging
from collections import Counter, defaultdict
from typing import Dict, List

import numpy as np

LOGGER = logging.getLogger(__name__)


def export_item_cooccurrence(pg, redis_client, top_n: int = 10, ttl: int = 86400, min_support: int = 2) -> int:
  """Похожие товары по совместным лайкам: кто лайкнул A, часто лайкает B.
  Пишет similar:{item_id} -> JSON list, отсортированный по силе связи.
  Пары с числом совпадений < min_support отбрасываются как шум."""
  try:
      with pg.cursor() as cur:
          cur.execute("SELECT user_id, item_id FROM actions WHERE action = 1")
          rows = cur.fetchall()
  except Exception as e:
      LOGGER.warning(f"[exports] cooccurrence query failed: {e}")
      return 0

  user_items: Dict[str, List[str]] = defaultdict(list)
  for u, i in rows:
      u, i = str(u), str(i)
      if i not in user_items[u]:
          user_items[u].append(i)

  pair_counts: Counter = Counter()
  for liked in user_items.values():
      if len(liked) < 2:
          continue
      for a in range(len(liked)):
          for b in range(a + 1, len(liked)):
              pair_counts[(liked[a], liked[b])] += 1

  per_item: Dict[str, List] = defaultdict(list)
  for (a, b), c in pair_counts.items():
      if c < min_support:
          continue
      per_item[a].append((b, c))
      per_item[b].append((a, c))

  written = 0
  pipe = redis_client.pipeline()
  for item, lst in per_item.items():
      lst.sort(key=lambda x: -x[1])
      pipe.set(f"similar:{item}", json.dumps([x[0] for x in lst[:top_n]]), ex=ttl)
      written += 1
  pipe.execute()
  LOGGER.info(f"[exports] wrote similar:* (co-occurrence) for {written} items")
  return written


def export_user_likes(pg, redis_client, ttl: int = 86400, max_per_user: int = 20) -> int:
  """Пишет лайки пользователей в Redis: likes:{user_id} -> JSON list.

  Схема: таблица actions, колонки user_id, item_id, action (like = 1).
  """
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


def export_item_similarity(als_result: Dict, redis_client, top_n: int = 10, ttl: int = 86400) -> int:
  """Запасной вариант: похожие по косинусу item-факторов ALS.
  Сейчас не вызывается — держим на случай отката от co-occurrence."""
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
  sim = normed @ normed.T

  written = 0
  pipe = redis_client.pipeline()
  for i, item_id in enumerate(items):
      scores = sim[i].copy()
      scores[i] = -np.inf
      top = np.argsort(-scores)[:top_n]
      pipe.set(f"similar:{item_id}", json.dumps([items[j] for j in top]), ex=ttl)
      written += 1
  pipe.execute()
  LOGGER.info(f"[exports] wrote similar:* (ALS cosine) for {written} items")
  return written
