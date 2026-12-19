# regular_pipeline/recs.py

import json
import logging
from typing import Dict, List, Optional, Tuple

import numpy as np

from .config import (
    RECS_CACHE_TTL,
    RECS_CANDIDATES,
    RECS_POOL_SIZE,
)
from .training.ranking import (
    _fetch_item_global_stats,
    _fetch_user_global_stats,
    _als_score,
)

LOGGER = logging.getLogger(__name__)


def _fetch_interacted(pg) -> Dict[str, set]:
    """Что пользователь уже оценил (и лайкнул, и дизлайкнул)."""
    with pg.cursor() as cur:
        cur.execute("SELECT user_id, item_id FROM mart")
        result: Dict[str, set] = {}
        for u, i in cur.fetchall():
            result.setdefault(str(u), set()).add(str(i))
    return result


def _score_candidates_with_ranker(
    ranker,
    als_result: Dict,
    candidates: List[Tuple[str, float]],  # (item_id, als_score)
    user_id: str,
    item_stats: Dict,
    user_stats: Dict,
) -> List[str]:
    """Скорим кандидатов ранкером. Если ранкера нет — возвращаем ALS-порядок."""
    if ranker is None:
        return [c[0] for c in candidates]

    u_stat = user_stats.get(str(user_id), {
        "likes": 0, "dislikes": 0, "views": 0, "avg_action": 0.0,
    })

    X = []
    for item_id, als_sc in candidates:
        i_stat = item_stats.get(str(item_id), {
            "likes": 0, "dislikes": 0, "views": 0, "avg_action": 0.0,
        })
        X.append([
            float(als_sc),
            float(i_stat["likes"]),
            float(i_stat["dislikes"]),
            float(i_stat["views"]),
            float(i_stat["avg_action"]),
            float(np.log1p(i_stat["views"])),
            float(u_stat["likes"]),
            float(u_stat["dislikes"]),
            float(u_stat["views"]),
            float(u_stat["avg_action"]),
        ])

    X = np.asarray(X, dtype=np.float32)
    try:
        ranker_scores = ranker.predict(X)
    except Exception as e:
        LOGGER.warning(f"Ranker predict failed, fallback to ALS: {e}")
        return [c[0] for c in candidates]

    ranked = sorted(
        zip([c[0] for c in candidates], ranker_scores),
        key=lambda x: -x[1],
    )
    return [c[0] for c in ranked]


def generate_and_cache(
    pg,
    redis_db,
    als_result: Dict,
    ranker_result: Optional[Dict],
) -> None:
    """
    Для каждого пользователя из ALS:
      1) кандидаты = top-N по ALS-score (исключая уже оценённые)
      2) реранк через CatBoostRanker (если есть)
      3) пишем top-RECS_POOL_SIZE в Redis (recommendation_service отфильтрует watched и возьмёт TOP_K)
    """
    LOGGER.info("=== Generating recommendations ===")

    if not als_result:
        LOGGER.warning("No ALS result — skip recs generation")
        return

    user_factors = als_result["user_factors"]      # (n_users, dim)
    item_factors = als_result["item_factors"]      # (n_items, dim)
    users = als_result["users"]
    items = als_result["items"]
    user_idx = als_result["user_idx"]

    interacted = _fetch_interacted(pg)
    item_stats = _fetch_item_global_stats(pg)
    user_stats = _fetch_user_global_stats(pg)
    ranker = ranker_result["model"] if ranker_result else None

    n_written = 0

    for user_id in users:
        u_i = user_idx.get(str(user_id))
        if u_i is None:
            continue

        u_vec = user_factors[u_i]  # (dim,)
        scores = item_factors @ u_vec  # (n_items,) — dot product for all items

        top_item_idxs = np.argsort(-scores)[:RECS_CANDIDATES]

        seen = interacted.get(str(user_id), set())
        candidates: List[Tuple[str, float]] = []
        for i_i in top_item_idxs:
            item_id = items[int(i_i)]
            if item_id in seen:
                continue
            candidates.append((item_id, float(scores[int(i_i)])))
            if len(candidates) >= RECS_POOL_SIZE:
                break

        if not candidates:
            continue

        ordered = _score_candidates_with_ranker(
            ranker, als_result, candidates, str(user_id), item_stats, user_stats
        )

        try:
            redis_db.setex(
                f"recs:{user_id}",
                RECS_CACHE_TTL,
                json.dumps({"item_ids": ordered[:RECS_POOL_SIZE]}),
            )
            n_written += 1
        except Exception as e:
            LOGGER.warning(f"Redis setex failed for user {user_id}: {e}")

    LOGGER.info(f"=== Recommendations cached for {n_written} users ===")