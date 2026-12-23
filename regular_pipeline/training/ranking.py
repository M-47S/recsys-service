# regular_pipeline/training/ranking.py

import logging
import os
import time
from collections import Counter, defaultdict
from typing import Dict, List, Optional, Set, Tuple

import mlflow
import mlflow.catboost
import numpy as np
import optuna
from catboost import CatBoostRanker, Pool
from mlflow.tracking import MlflowClient

from ..config import (
    EXPS,
    OPTUNA_RANK_STUDY_NAME,
    OPTUNA_STORAGE,
    OPTUNA_TIMEOUT_PER_TRIAL,
    RANKER_DEFAULT_PARAMS,
    RANKER_EVAL_METRIC,
    RANKER_N_TRIALS,
    REGS,
    mlflow_config,
)

LOGGER = logging.getLogger(__name__)
optuna.logging.set_verbosity(optuna.logging.WARNING)


# ═══════════════════════════════════════════════════════
# MLflow helpers
# ═══════════════════════════════════════════════════════

def _get_or_create_experiment(client: MlflowClient, experiment_name: str) -> str:
    exp = client.get_experiment_by_name(experiment_name)
    if exp is not None:
        return exp.experiment_id

    artifact_location = None
    if not mlflow_config["TRACKING_URI"].startswith("http"):
        artifact_location = mlflow_config.get("ARTIFACT_ROOT")

    kwargs = {
        "name": experiment_name,
        "tags": EXPS.get("RANK", {}).get("tags", {}),
    }
    if artifact_location:
        kwargs["artifact_location"] = artifact_location

    exp_id = client.create_experiment(**kwargs)
    LOGGER.info(
        f"[mlflow] Created experiment '{experiment_name}' "
        f"(id={exp_id}, artifacts={artifact_location or 'server-default'})"
    )
    return exp_id


def _ensure_optuna_storage() -> None:
    if OPTUNA_STORAGE.startswith("sqlite:///"):
        path = OPTUNA_STORAGE.replace("sqlite:///", "")
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)


def _get_or_create_study() -> optuna.Study:
    _ensure_optuna_storage()
    return optuna.create_study(
        study_name=f"{OPTUNA_RANK_STUDY_NAME}_v3",
        storage=OPTUNA_STORAGE,
        direction="maximize",
        load_if_exists=True,
        sampler=optuna.samplers.TPESampler(seed=42),
    )


def _promote_model(client: MlflowClient, model_name: str, run_id: str) -> Optional[str]:
    try:
        versions = client.search_model_versions(f"name='{model_name}'")
        run_versions = [v for v in versions if v.run_id == run_id]
        if not run_versions:
            return None
        latest = max(run_versions, key=lambda v: int(v.version))
        client.transition_model_version_stage(
            name=model_name,
            version=latest.version,
            stage="Staging",
            archive_existing_versions=True,
        )
        LOGGER.info(
            f"[mlflow] Registered model '{model_name}' version {latest.version} "
            f"promoted to Staging"
        )
        return latest.version
    except Exception as e:
        LOGGER.warning(f"[mlflow] Failed to promote '{model_name}': {e}")
        return None


# ═══════════════════════════════════════════════════════
# Data prep
# ═══════════════════════════════════════════════════════

def _fetch_mart(pg) -> List[Tuple[str, str, float, int]]:
    with pg.cursor() as cur:
        cur.execute(
            "SELECT user_id, item_id, mean_action, views FROM mart ORDER BY user_id"
        )
        return cur.fetchall()


def _fetch_rank_dataset(pg, neg_per_pos: int = 3, seed: int = 42):
    rng = np.random.RandomState(seed)

    with pg.cursor() as cur:
        try:
            cur.execute(
                "SELECT user_id, item_id, action, EXTRACT(EPOCH FROM ts)::bigint "
                "FROM actions ORDER BY ts"
            )
            actions = cur.fetchall()
        except Exception:
            pg.rollback()
            LOGGER.warning("[rank] колонка ts не найдена — сплит по времени деградирует")
            cur.execute("SELECT user_id, item_id, action FROM actions")
            actions = [(u, i, a, None) for u, i, a in cur.fetchall()]

        try:
            cur.execute("SELECT item_id FROM items")
            catalog = [str(r[0]) for r in cur.fetchall()]
        except Exception:
            pg.rollback()
            catalog = sorted({str(i) for _, i, _, _ in actions})

    rows: List[Tuple[str, str, float, Optional[float]]] = []
    user_seen: Dict[str, Set[str]] = defaultdict(set)

    for u, i, a, ts in actions:
        u, i = str(u), str(i)
        target = 1.0 if int(a) == 1 else 0.0
        user_seen[u].add(i)
        rows.append((u, i, target, float(ts) if ts is not None else None))

    pos_users = sorted({u for u, _, tgt, _ in rows if tgt == 1.0})
    for u in pos_users:
        seen = user_seen.get(u, set())
        added, attempts = 0, 0
        while added < neg_per_pos and attempts < neg_per_pos * 10 and catalog:
            it = catalog[rng.randint(len(catalog))]
            attempts += 1
            if it in seen:
                continue
            seen.add(it)
            rows.append((u, it, 0.0, None))
            added += 1

    return rows


def _fetch_item_global_stats(pg) -> Dict[str, Dict[str, float]]:
    with pg.cursor() as cur:
        cur.execute(
            """
            SELECT item_id,
                SUM(CASE WHEN action = 1  THEN 1 ELSE 0 END) AS likes,
                SUM(CASE WHEN action = -1 THEN 1 ELSE 0 END) AS dislikes,
                COUNT(*) AS views
            FROM actions
            GROUP BY item_id
            """
        )
        stats: Dict[str, Dict[str, float]] = {}
        for item_id, likes, dislikes, views in cur.fetchall():
            likes, dislikes, views = int(likes or 0), int(dislikes or 0), int(views or 0)
            avg = (likes - dislikes) / max(views, 1)
            stats[str(item_id)] = {
                "likes": likes,
                "dislikes": dislikes,
                "views": views,
                "avg_action": float(avg),
            }
        return stats


def _fetch_user_global_stats(pg) -> Dict[str, Dict[str, float]]:
    with pg.cursor() as cur:
        cur.execute(
            """
            SELECT user_id,
                SUM(CASE WHEN action = 1  THEN 1 ELSE 0 END) AS likes,
                SUM(CASE WHEN action = -1 THEN 1 ELSE 0 END) AS dislikes,
                COUNT(*) AS views
            FROM actions
            GROUP BY user_id
            """
        )
        stats: Dict[str, Dict[str, float]] = {}
        for user_id, likes, dislikes, views in cur.fetchall():
            likes, dislikes, views = int(likes or 0), int(dislikes or 0), int(views or 0)
            avg = (likes - dislikes) / max(views, 1)
            stats[str(user_id)] = {
                "likes": likes,
                "dislikes": dislikes,
                "views": views,
                "avg_action": float(avg),
            }
        return stats


def _fetch_cooccur(pg, min_support: int = 1) -> Dict[str, Dict[str, int]]:
    with pg.cursor() as cur:
        cur.execute("SELECT user_id, item_id FROM actions WHERE action = 1")
        rows = cur.fetchall()

    user_items: Dict[str, List[str]] = defaultdict(list)
    for u, i in rows:
        u, i = str(u), str(i)
        if i not in user_items[u]:
            user_items[u].append(i)

    pair_counts: Counter = Counter()
    for liked in user_items.values():
        for a in range(len(liked)):
            for b in range(a + 1, len(liked)):
                pair_counts[(liked[a], liked[b])] += 1
                pair_counts[(liked[b], liked[a])] += 1

    cooccur: Dict[str, Dict[str, int]] = defaultdict(dict)
    for (a, b), c in pair_counts.items():
        if c >= min_support:
            cooccur[a][b] = c
    return cooccur


def _fetch_genres(pg) -> Dict[str, Set[str]]:
    try:
        with pg.cursor() as cur:
            cur.execute("SELECT item_id, genres FROM items")
            result: Dict[str, Set[str]] = {}
            for item_id, genres in cur.fetchall():
                if genres is None:
                    genres = []
                result[str(item_id)] = {str(g) for g in genres}
            return result
    except Exception as e:
        LOGGER.warning(f"[rank] genres query failed: {e}")
        try:
            pg.rollback()
        except Exception:
            pass
        return {}


def _compute_user_genres(
    liked_by_user: Dict[str, Set[str]],
    genre_map: Dict[str, Set[str]],
) -> Dict[str, Set[str]]:
    user_genres: Dict[str, Set[str]] = defaultdict(set)
    for u, liked in liked_by_user.items():
        for item_id in liked:
            user_genres[u] |= genre_map.get(str(item_id), set())
    return user_genres


def _als_score(als_result: Dict, user_id: str, item_id: str) -> float:
    u_idx = als_result["user_idx"].get(str(user_id))
    i_idx = als_result["item_idx"].get(str(item_id))
    if u_idx is None or i_idx is None:
        return 0.0
    return float(np.dot(als_result["user_factors"][u_idx], als_result["item_factors"][i_idx]))


def build_features(
    pairs: List[Tuple[str, str]],
    als_result: Dict,
    item_stats: Dict[str, Dict[str, float]],
    user_stats: Dict[str, Dict[str, float]],
    cooccur: Dict[str, Dict[str, int]],
    liked_by_user: Dict[str, Set[str]],
    genre_map: Dict[str, Set[str]],
    user_genres: Dict[str, Set[str]],
) -> np.ndarray:
    """
    14 признаков. Порядок должен совпадать с
    regular_pipeline/recs.py::_score_candidates_with_ranker.
    """
    features = []
    for user_id, item_id in pairs:
        als_sc = _als_score(als_result, user_id, item_id)
        u_liked = liked_by_user.get(str(user_id), set())
        links = cooccur.get(str(item_id), {})
        co_max = float(max((links.get(i, 0) for i in u_liked), default=0.0))
        co_sum = float(sum(links.get(i, 0) for i in u_liked))
        i_stat = item_stats.get(
            str(item_id),
            {"likes": 0, "dislikes": 0, "views": 0, "avg_action": 0.0},
        )
        u_stat = user_stats.get(
            str(user_id),
            {"likes": 0, "dislikes": 0, "views": 0, "avg_action": 0.0},
        )
        item_genres = genre_map.get(str(item_id), set())
        u_genres = user_genres.get(str(user_id), set())
        genre_overlap = float(len(item_genres & u_genres))
        genre_ratio = genre_overlap / max(1.0, float(len(item_genres)))

        features.append([
            als_sc,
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
    return np.asarray(features, dtype=np.float32)


FEATURE_NAMES = [
    "als_score",
    "co_max",
    "co_sum",
    "item_likes",
    "item_dislikes",
    "item_views",
    "item_avg_action",
    "item_log_views",
    "user_likes",
    "user_dislikes",
    "user_views",
    "user_avg_action",
    "genre_overlap",
    "genre_ratio",
]


def _make_group_ids(user_ids: List[str]) -> List[int]:
    mapping: Dict[str, int] = {}
    group_ids: List[int] = []
    next_id = 0
    for u in user_ids:
        u = str(u)
        if u not in mapping:
            mapping[u] = next_id
            next_id += 1
        group_ids.append(mapping[u])
    return group_ids


def _split_by_time(rows, train_frac: float = 0.8):
    ts = sorted(r[3] for r in rows if r[3] is not None)
    if len(ts) < 10:
        return np.arange(len(rows)), np.array([], dtype=int)
    t_split = ts[int(len(ts) * train_frac)]
    train_idx = [i for i, r in enumerate(rows) if r[3] is None or r[3] < t_split]
    val_idx = [i for i, r in enumerate(rows) if r[3] is not None and r[3] >= t_split]
    return np.asarray(train_idx, dtype=int), np.asarray(val_idx, dtype=int)


# ═══════════════════════════════════════════════════════
# Optuna objective
# ═══════════════════════════════════════════════════════

def _extract_ndcg(model: CatBoostRanker) -> float:
    try:
        best_score = model.get_best_score()
    except Exception:
        return 0.0
    for set_name in ("validation", "learn"):
        metrics = best_score.get(set_name)
        if not metrics:
            continue
        for metric_name, metric_val in metrics.items():
            if "NDCG" in metric_name:
                return float(metric_val)
    return 0.0


def _ranker_objective(
    trial: optuna.Trial,
    train_pool: Pool,
    val_pool: Optional[Pool],
    log_nested: bool = True,
) -> float:
    params = {
        "iterations": trial.suggest_int("iterations", 100, 300),
        "learning_rate": trial.suggest_float("learning_rate", 0.05, 0.2, log=True),
        "depth": trial.suggest_int("depth", 4, 6),
        "l2_leaf_reg": trial.suggest_float("l2_leaf_reg", 1e-2, 20.0, log=True),
        "subsample": trial.suggest_float("subsample", 0.6, 0.8),
        "bootstrap_type": "Bernoulli",
        "rsm": trial.suggest_float("rsm", 0.5, 0.8),
    }

    t0 = time.time()
    model = CatBoostRanker(
        iterations=params["iterations"],
        depth=params["depth"],
        learning_rate=params["learning_rate"],
        l2_leaf_reg=params["l2_leaf_reg"],
        subsample=params["subsample"],
        bootstrap_type=params.get("bootstrap_type", "Bernoulli"),
        rsm=params["rsm"],
        loss_function="QueryRMSE",
        eval_metric=RANKER_EVAL_METRIC,
        random_seed=42,
        verbose=False,
    )
    try:
        model.fit(
            train_pool,
            eval_set=val_pool,
            use_best_model=val_pool is not None,
        )
    except Exception as e:
        LOGGER.warning(f"[rank] trial {trial.number} failed: {e}")
        raise optuna.TrialPruned()
    fit_time = time.time() - t0

    ndcg = _extract_ndcg(model)
    best_iter = int(model.get_best_iteration()) if val_pool is not None else params["iterations"]

    if log_nested and mlflow.active_run() is not None:
        try:
            with mlflow.start_run(nested=True, run_name=f"ranker_trial_{trial.number}"):
                mlflow.log_params(params)
                mlflow.log_metrics({
                    "val_ndcg_at_10": ndcg,
                    "best_iteration": best_iter,
                    "fit_time_sec": fit_time,
                })
        except Exception as e:
            LOGGER.warning(f"[rank] Nested MLflow log failed: {e}")

    return ndcg


# ═══════════════════════════════════════════════════════
# Training
# ═══════════════════════════════════════════════════════

def train(pg, als_result: Dict) -> Optional[Dict]:
    LOGGER.info("══════════ RANKER TRAINING ══════════")

    if not als_result:
        LOGGER.warning("[rank] нет ALS результата — пропускаем")
        return None

    rows = _fetch_rank_dataset(pg, neg_per_pos=3)
    if len(rows) < 100:
        LOGGER.warning("[rank] dataset too small — пропускаем")
        return None

    pairs = [(str(u), str(i)) for u, i, _, _ in rows]
    user_ids = [str(u) for u, _, _, _ in rows]
    targets = np.asarray([tgt for _, _, tgt, _ in rows], dtype=np.float32)

    item_stats = _fetch_item_global_stats(pg)
    user_stats = _fetch_user_global_stats(pg)
    cooccur = _fetch_cooccur(pg, min_support=1)
    genre_map = _fetch_genres(pg)
    liked_by_user: Dict[str, Set[str]] = defaultdict(set)
    for u, i, tgt, _ in rows:
        if tgt == 1.0:
            liked_by_user[u].add(i)
    user_genres = _compute_user_genres(liked_by_user, genre_map)

    X = build_features(
        pairs, als_result, item_stats, user_stats, cooccur,
        liked_by_user, genre_map, user_genres,
    )
    group_ids = _make_group_ids(user_ids)

    train_idx, val_idx = _split_by_time(rows, train_frac=0.8)
    train_idx = np.asarray(sorted(train_idx, key=lambda i: group_ids[i]), dtype=int)
    if len(val_idx) > 0:
        val_idx = np.asarray(sorted(val_idx, key=lambda i: group_ids[i]), dtype=int)
    LOGGER.info(f"[rank] data: total={len(rows)}, train={len(train_idx)}, val={len(val_idx)}")

    train_pool = Pool(
        data=X[train_idx],
        label=targets[train_idx],
        group_id=[group_ids[i] for i in train_idx],
    )
    val_pool = (
        Pool(
            data=X[val_idx],
            label=targets[val_idx],
            group_id=[group_ids[i] for i in val_idx],
        )
        if len(val_idx) > 0
        else None
    )

    run = None
    client = None
    try:
        mlflow.set_tracking_uri(mlflow_config["TRACKING_URI"])
        client = MlflowClient(tracking_uri=mlflow_config["TRACKING_URI"])
        exp_id = _get_or_create_experiment(client, EXPS["RANK"]["name"])
        run = mlflow.start_run(
            experiment_id=exp_id,
            run_name=f"ranker_train_{int(time.time())}",
            tags={
                **EXPS["RANK"].get("tags", {}),
                "user": mlflow_config["USER"],
            },
        )
        LOGGER.info(f"[mlflow] run_id={run.info.run_id}, experiment_id={exp_id}")
    except Exception as e:
        LOGGER.warning(f"[mlflow] недоступен: {e}. Обучение без логирования.")
        run = None
        client = None

    try:
        if val_pool is not None:
            t_optuna = time.time()
            study = _get_or_create_study()
            LOGGER.info(
                f"[optuna] study '{study.study_name}': "
                f"existing trials={len(study.trials)}"
            )
            study.optimize(
                lambda t: _ranker_objective(t, train_pool, val_pool, log_nested=True),
                n_trials=RANKER_N_TRIALS,
                timeout=RANKER_N_TRIALS * OPTUNA_TIMEOUT_PER_TRIAL,
                show_progress_bar=False,
            )
            optuna_time = time.time() - t_optuna

            best_params = dict(study.best_params)
            best_value = float(study.best_value)
            LOGGER.info(
                f"[optuna] best ndcg@10={best_value:.4f} "
                f"params={best_params} "
                f"({optuna_time:.1f}s, {RANKER_N_TRIALS} trials)"
            )

            if run is not None:
                mlflow.log_metric("optuna_best_val_ndcg_at_10", best_value)
                mlflow.log_metric("optuna_time_sec", optuna_time)
                mlflow.log_params({f"best_{k}": v for k, v in best_params.items()})
        else:
            LOGGER.info("[rank] no val set — using default params")
            best_params = dict(RANKER_DEFAULT_PARAMS)
            best_params.setdefault("bootstrap_type", "Bernoulli")

        order_full = np.argsort(np.asarray(group_ids), kind="stable")
        full_pool = Pool(
            data=X[order_full],
            label=targets[order_full],
            group_id=[group_ids[i] for i in order_full],
        )
        t_final = time.time()
        final_model = CatBoostRanker(
            iterations=best_params["iterations"],
            depth=best_params["depth"],
            learning_rate=best_params["learning_rate"],
            l2_leaf_reg=best_params["l2_leaf_reg"],
            subsample=best_params["subsample"],
            bootstrap_type=best_params.get("bootstrap_type", "Bernoulli"),
            rsm=best_params["rsm"],
            loss_function="QueryRMSE",
            eval_metric=RANKER_EVAL_METRIC,
            random_seed=42,
            verbose=False,
        )
        final_model.fit(full_pool)
        final_time = time.time() - t_final

        LOGGER.info(f"[rank] final model trained in {final_time:.1f}s")

        if run is not None:
            mlflow.log_params({
                "final_iterations": best_params["iterations"],
                "final_depth": best_params["depth"],
                "final_learning_rate": best_params["learning_rate"],
                "final_l2_leaf_reg": best_params["l2_leaf_reg"],
                "final_subsample": best_params["subsample"],
                "final_rsm": best_params["rsm"],
                "n_train_samples": int(len(train_idx)),
                "n_val_samples": int(len(val_idx)),
                "n_features": int(X.shape[1]),
            })
            mlflow.log_metric("final_fit_time_sec", final_time)

            try:
                mlflow.catboost.log_model(
                    cb_model=final_model,
                    artifact_path="ranker_model",
                    registered_model_name=REGS["RANK"]["name"],
                )
                version = _promote_model(client, REGS["RANK"]["name"], run.info.run_id)
                if version is not None:
                    mlflow.set_tag("ranker_model_version", version)
                LOGGER.info(
                    f"[mlflow] Ranker registered (version={version}, run_id={run.info.run_id})"
                )
            except Exception as e:
                LOGGER.warning(f"[mlflow] log_model failed: {e}")

    finally:
        if run is not None:
            mlflow.end_run()

    LOGGER.info("══════════ RANKER DONE ══════════")
    return {
        "model": final_model,
        "feature_names": list(FEATURE_NAMES),
    }