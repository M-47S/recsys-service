# regular_pipeline/training/ranking.py

import logging
import os
import time
from typing import Dict, List, Optional, Tuple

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
        study_name=OPTUNA_RANK_STUDY_NAME,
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
) -> np.ndarray:
    features = []
    for user_id, item_id in pairs:
        als_sc = _als_score(als_result, user_id, item_id)
        i_stat = item_stats.get(
            str(item_id),
            {"likes": 0, "dislikes": 0, "views": 0, "avg_action": 0.0},
        )
        u_stat = user_stats.get(
            str(user_id),
            {"likes": 0, "dislikes": 0, "views": 0, "avg_action": 0.0},
        )
        features.append([
            als_sc,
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
    return np.asarray(features, dtype=np.float32)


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


def _split_by_groups(group_ids: List[int], train_frac: float = 0.8):
    unique = sorted(set(group_ids))
    n = len(unique)
    if n < 5:
        return np.arange(len(group_ids)), np.array([], dtype=int)
    n_train = int(n * train_frac)
    train_groups = set(unique[:n_train])
    train_idx = [i for i, g in enumerate(group_ids) if g in train_groups]
    val_idx = [i for i, g in enumerate(group_ids) if g not in train_groups]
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
    # ── Сетка гиперпараметров для CatBoostRanker ────────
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
    """
    Полный цикл обучения CatBoostRanker (loss=QueryRMSE, grouping=user):
      1. Train/val split по пользователям
      2. Optuna study (TPE) — N trials
      3. Финальная модель на всех данных с best_params
      4. MLflow: parent run + nested trials + registry (Staging)
    """
    LOGGER.info("══════════ RANKER TRAINING ══════════")

    if not als_result:
        LOGGER.warning("[rank] нет ALS результата — пропускаем")
        return None

    rows = _fetch_mart(pg)
    if not rows:
        LOGGER.warning("[rank] mart пуст — пропускаем")
        return None

    pairs = [(str(u), str(i)) for u, i, _, _ in rows]
    user_ids = [str(u) for u, _, _, _ in rows]
    targets = np.asarray(
        [1.0 if float(mean) > 0 else 0.0 for _, _, mean, _ in rows],
        dtype=np.float32,
    )

    item_stats = _fetch_item_global_stats(pg)
    user_stats = _fetch_user_global_stats(pg)
    X = build_features(pairs, als_result, item_stats, user_stats)
    group_ids = _make_group_ids(user_ids)

    train_idx, val_idx = _split_by_groups(group_ids, train_frac=0.8)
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

    # ── MLflow setup ────────────────────────────────────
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
        # ── Optuna ──────────────────────────────────────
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

        # ── Финальная модель на всех данных ─────────────
        full_pool = Pool(data=X, label=targets, group_id=group_ids)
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
        "feature_names": [
            "als_score",
            "item_likes",
            "item_dislikes",
            "item_views",
            "item_avg_action",
            "item_log_views",
            "user_likes",
            "user_dislikes",
            "user_views",
            "user_avg_action",
        ],
    }