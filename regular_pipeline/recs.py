# regular_pipeline/recs.py

import json
import logging
from collections import defaultdict
from typing import Dict, List, Optional, Set, Tuple

import numpy as np

from .config import (
    RECS_CACHE_TTL,
    RECS_CANDIDATES,
    RECS_POOL_SIZE,
)
from .training.ranking import (
    _fetch_item_global_stats,
    _fetch_user_global_stats,
    _fetch_cooccur,
    _fetch_genres,
    _compute_user_genres,
    _als_score,
)

LOGGER = logging.getLogger(__name__)


def _fetch_interacted(pg) -> Dict[str, Set[str]]:
    with pg.cursor() as cur:
        cur.execute("SELECT user_id, item_id FROM mart")
        result: Dict[str, Set[str]] = {}
        for u, i in cur.fetchall():
            result.setdefault(str(u), set()).add(str(i))
    return result


def _fetch_liked_by_user(pg) -> Dict[str, Set[str]]:
    with pg.cursor() as cur:
        cur.execute("SELECT user_id, item_id FROM actions WHERE action = 1")
        result: Dict[str, Set[str]] = defaultdict(set)
        for u, i in cur.fetchall():
            result[str(u)].add(str(i))
    return result


# ═══════════════════════════════════════════════════════
# 1. GLOBAL POPULAR (для cold start)
# ═══════════════════════════════════════════════════════

def _update_popular(pg, redis_db, top_n: int = 200, ttl: int = 600) -> int:
    """Top items по лайкам -> Redis 'top_items'."""
    with pg.cursor() as cur:
        cur.execute(
            """
            SELECT item_id,
                   SUM(CASE WHEN action = 1 THEN 1 ELSE 0 END) AS likes
            FROM actions
            GROUP BY item_id
            HAVING SUM(CASE WHEN action = 1 THEN 1 ELSE 0 END) > 0
            ORDER BY likes DESC
            LIMIT %s
            """,
            (top_n,),
        )
        rows = cur.fetchall()

    if not rows:
        LOGGER.info("[recs] no popular items yet")
        return 0

    popular = [str(r[0]) for r in rows]
    redis_db.setex("top_items", ttl, json.dumps(popular))
    LOGGER.info(f"[recs] wrote top_items: {len(popular)} items")
    return len(popular)


# ═══════════════════════════════════════════════════════
# 2. CONTENT-BASED (для warm users с лайками, но без ALS)
# ═══════════════════════════════════════════════════════

def content_based_recs(pg, redis_db, pool_size: int = 50, ttl: int = 600) -> int:
    """
    Для каждого пользователя с лайками:
      user_genres = union genres of liked items
      candidates = items с пересечением по жанрам
      score = |item_genres ∩ user_genres| / |item_genres|
    Пишет recs:{uid} для всех warm users (даже если ALS их не покрыл).
    """
    item_genres = _fetch_genres(pg)
    if not item_genres:
        LOGGER.info("[recs] content_based: no genres in items table")
        return 0

    liked = _fetch_liked_by_user(pg)
    if not liked:
        LOGGER.info("[recs] content_based: no likes yet")
        return 0

    by_genre: Dict[str, Set[str]] = defaultdict(set)
    for item_id, gs in item_genres.items():
        for g in gs:
            by_genre[g].add(item_id)

    with pg.cursor() as cur:
        cur.execute("SELECT user_id, item_id FROM actions")
        seen_by_user: Dict[str, Set[str]] = defaultdict(set)
        for u, i in cur.fetchall():
            seen_by_user[str(u)].add(str(i))

    written = 0
    for user_id, liked_items in liked.items():
        user_genres: Set[str] = set()
        for it in liked_items:
            user_genres |= item_genres.get(it, set())
        if not user_genres:
            continue

        candidates: Set[str] = set()
        for g in user_genres:
            candidates |= by_genre.get(g, set())
        candidates -= seen_by_user.get(str(user_id), set())
        if not candidates:
            continue

        scored = []
        for cid in candidates:
            cg = item_genres.get(cid, set())
            overlap = len(cg & user_genres)
            ratio = overlap / max(1, len(cg))
            scored.append((cid, ratio, overlap))
        scored.sort(key=lambda x: (-x[1], -x[2]))

        # Простейший MMR: не даём дублировать жанры
        chosen: List[str] = []
        chosen_genres_sets: List[Set[str]] = []
        for cid, ratio, overlap in scored:
            if len(chosen) >= pool_size:
                break
            cg = item_genres.get(cid, set())
            if chosen_genres_sets:
                max_sim = max(
                    len(cg & sg) / max(1, len(cg | sg))
                    for sg in chosen_genres_sets
                )
                if max_sim > 0.85:
                    continue
            chosen.append(cid)
            chosen_genres_sets.append(cg)

        if chosen:
            redis_db.setex(
                f"recs:{user_id}", ttl,
                json.dumps({"item_ids": chosen[:pool_size]}),
            )
            written += 1

    LOGGER.info(f"[recs] content_based cached for {written} users")
    return written


# ═══════════════════════════════════════════════════════
# 3. ALS + RANKER
# ═══════════════════════════════════════════════════════

def _add_similar_candidates(
    als_result: Dict,
    liked: Set[str],
    seen: Set[str],
    top_per_liked: int = 10,
) -> Set[str]:
    if not liked:
        return set()
    items = als_result["items"]
    item_factors = als_result["item_factors"]
    item_idx = als_result["item_idx"]

    norms = np.linalg.norm(item_factors, axis=1, keepdims=True)
    norms[norms == 0] = 1.0
    normed = item_factors / norms

    extra: Set[str] = set()
    for lk in liked:
        pos = item_idx.get(str(lk))
        if pos is None:
            continue
        sims = normed @ normed[pos]
        top_sim = np.argsort(-sims)[:top_per_liked]
        for j in top_sim:
            cand = items[int(j)]
            if cand not in seen and cand != str(lk):
                extra.add(cand)
    return extra


def _score_candidates_with_ranker(
    ranker,
    als_result: Dict,
    candidates: List[Tuple[str, float]],
    user_id: str,
    item_stats: Dict,
    user_stats: Dict,
    cooccur: Dict,
    liked_by_user: Dict,
    genre_map: Dict,
    user_genres: Dict,
) -> List[str]:
    """
    ВАЖНО: порядок фичей = 14, совпадает с ranking.build_features.
    """
    if ranker is None:
        return [c[0] for c in candidates]

    u_stat = user_stats.get(str(user_id), {
        "likes": 0, "dislikes": 0, "views": 0, "avg_action": 0.0,
    })
    u_liked = liked_by_user.get(str(user_id), set())
    u_genres = user_genres.get(str(user_id), set())

    X = []
    for item_id, als_sc in candidates:
        links = cooccur.get(str(item_id), {})
        co_max = float(max((links.get(i, 0) for i in u_liked), default=0.0))
        co_sum = float(sum(links.get(i, 0) for i in u_liked))
        i_stat = item_stats.get(str(item_id), {
            "likes": 0, "dislikes": 0, "views": 0, "avg_action": 0.0,
        })
        item_genres = genre_map.get(str(item_id), set())
        genre_overlap = float(len(item_genres & u_genres))
        genre_ratio = genre_overlap / max(1.0, float(len(item_genres)))

        X.append([
            float(als_sc),
            co_max,
            co_sum,
            float(i_stat["likes"]),
            float(i_stat["dislikes"]),
            float(i_stat["views"]),
            float(i_stat["avg_action"]),
            float(np.log1p(i_stat["views"])),
            float(u_stat["likes"]),
            float(u_stat["dislikes"]),
            float(u_stat["views"]),
            float(u_stat["avg_action"]),
            genre_overlap,
            genre_ratio,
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
    LOGGER.info("=== Generating recommendations ===")

    if not als_result:
        LOGGER.warning("No ALS result — skip recs generation")
        return

    user_factors = als_result["user_factors"]
    item_factors = als_result["item_factors"]
    users = als_result["users"]
    items = als_result["items"]
    user_idx = als_result["user_idx"]
    item_idx = als_result["item_idx"]

    interacted = _fetch_interacted(pg)
    liked_by_user = _fetch_liked_by_user(pg)
    item_stats = _fetch_item_global_stats(pg)
    user_stats = _fetch_user_global_stats(pg)
    cooccur = _fetch_cooccur(pg, min_support=1)
    genre_map = _fetch_genres(pg)
    user_genres = _compute_user_genres(liked_by_user, genre_map)
    ranker = ranker_result["model"] if ranker_result else None

    n_written = 0

    for user_id in users:
        u_i = user_idx.get(str(user_id))
        if u_i is None:
            continue

        u_vec = user_factors[u_i]
        scores = item_factors @ u_vec
        top_item_idxs = np.argsort(-scores)[:RECS_CANDIDATES]

        seen = interacted.get(str(user_id), set())
        candidates: List[Tuple[str, float]] = []
        candidate_ids: Set[str] = set()

        for i_i in top_item_idxs:
            item_id = items[int(i_i)]
            if item_id in seen:
                continue
            candidates.append((item_id, float(scores[int(i_i)])))
            candidate_ids.add(item_id)
            if len(candidates) >= RECS_POOL_SIZE:
                break

        liked = liked_by_user.get(str(user_id), set())
        extra_ids = _add_similar_candidates(
            als_result, liked, seen | candidate_ids, top_per_liked=10,
        )
        for cid in extra_ids:
            pos = item_idx.get(cid)
            if pos is None:
                continue
            candidates.append((cid, float(scores[pos])))
            candidate_ids.add(cid)
            if len(candidates) >= RECS_POOL_SIZE * 2:
                break

        if not candidates:
            continue

        ordered = _score_candidates_with_ranker(
            ranker, als_result, candidates, str(user_id),
            item_stats, user_stats, cooccur, liked_by_user,
            genre_map, user_genres,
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