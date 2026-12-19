# regular_pipeline/training/als.py

import json
import logging
import os
import tempfile
import time
from collections import defaultdict
from typing import Dict, List, Optional, Set, Tuple

import mlflow
import mlflow.pyfunc
import numpy as np
import optuna
from implicit.als import AlternatingLeastSquares
from mlflow.tracking import MlflowClient
from scipy.sparse import csr_matrix

from ..config import (
    ALS_DEFAULT_PARAMS,
    ALS_EVAL_MAX_USERS,
    ALS_HOLDOUT_FRAC,
    ALS_N_TRIALS,
    EXPS,
    OPTUNA_ALS_STUDY_NAME,
    OPTUNA_STORAGE,
    OPTUNA_TIMEOUT_PER_TRIAL,
    REGS,
    mlflow_config,
)

LOGGER = logging.getLogger(__name__)
optuna.logging.set_verbosity(optuna.logging.WARNING)

TOP_K_EVAL = 10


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
        "tags": EXPS.get("ALS", {}).get("tags", {}),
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
        study_name=OPTUNA_ALS_STUDY_NAME,
        storage=OPTUNA_STORAGE,
        direction="maximize",
        load_if_exists=True,
        sampler=optuna.samplers.TPESampler(seed=42),
    )


def _promote_model(client: MlflowClient, model_name: str, run_id: str) -> Optional[str]:
    """
    Находит последнюю версию модели, созданную из этого run, и переводит её в Staging.
    Возвращает номер версии.
    """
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
            f"promoted to Staging (archiving older versions)"
        )
        return latest.version
    except Exception as e:
        LOGGER.warning(f"[mlflow] Failed to promote model '{model_name}': {e}")
        return None


# ═══════════════════════════════════════════════════════
# Confidence function
# ═══════════════════════════════════════════════════════

def confidence_from_views(views: float, hill_k: float) -> float:
    """
    Hill / Michaelis-Menten: f(x) = x / (x + k).

    Отображает [0, ∞) → [0, 1), медленнее насыщается чем tanh:
        views=1  → 1/(1+k)
        views=10 → 10/(10+k)
    """
    if views <= 0 or hill_k <= 0:
        return 0.0
    return float(views) / (float(views) + float(hill_k))


# ═══════════════════════════════════════════════════════
# Data
# ═══════════════════════════════════════════════════════

def fetch_mart(pg) -> List[Tuple[str, str, float, int]]:
    with pg.cursor() as cur:
        cur.execute("SELECT user_id, item_id, mean_action, views FROM mart")
        return cur.fetchall()


def build_matrix(rows, hill_k: float):
    """Строим разреженную матрицу users × items (только mean_action > 0)."""
    users = sorted({str(u) for u, _, _, _ in rows})
    items = sorted({str(i) for _, i, _, _ in rows})
    user_idx = {u: idx for idx, u in enumerate(users)}
    item_idx = {i: idx for idx, i in enumerate(items)}

    data, row_idx, col_idx = [], [], []
    for user_id, item_id, mean_action, views in rows:
        mean_action = float(mean_action)
        if mean_action <= 0:
            continue
        conf = mean_action * confidence_from_views(float(views), hill_k)
        if conf <= 0:
            continue
        data.append(conf)
        row_idx.append(user_idx[str(user_id)])
        col_idx.append(item_idx[str(item_id)])

    matrix = csr_matrix(
        (
            np.asarray(data, dtype=np.float32),
            (np.asarray(row_idx), np.asarray(col_idx)),
        ),
        shape=(len(users), len(items)),
    )
    return matrix, users, items, user_idx, item_idx


def _split_train_val(rows, holdout_frac: float):
    """
    Holdout по пользователям: у каждого пользователя с >=5 позитивами
    откладываем holdout_frac позитивов в val.
    """
    by_user: Dict[str, List[Tuple[str, float, int]]] = defaultdict(list)
    for u, i, m, v in rows:
        if float(m) > 0:
            by_user[str(u)].append((str(i), float(m), int(v)))

    train_rows: List[Tuple[str, str, float, int]] = []
    val_data: List[Tuple[str, Set[str], Set[str]]] = []

    rng = np.random.RandomState(42)
    for u, items in by_user.items():
        if len(items) < 5:
            for i, m, v in items:
                train_rows.append((u, i, m, v))
            continue

        order = rng.permutation(len(items))
        items_shuffled = [items[idx] for idx in order]
        n_val = max(1, int(len(items_shuffled) * holdout_frac))
        val_items = items_shuffled[:n_val]
        train_items = items_shuffled[n_val:]

        for i, m, v in train_items:
            train_rows.append((u, i, m, v))

        val_data.append((
            u,
            {i for i, _, _ in val_items},
            {i for i, _, _ in train_items},
        ))

    return train_rows, val_data


# ═══════════════════════════════════════════════════════
# Evaluation
# ═══════════════════════════════════════════════════════

def _evaluate_precision_at_k(
    model: AlternatingLeastSquares,
    items: List[str],
    user_idx: Dict[str, int],
    val_data: List[Tuple[str, Set[str], Set[str]]],
    k: int = TOP_K_EVAL,
) -> float:
    """Precision@k на holdout: для val-пользователей скорим все items, top-k."""
    if not val_data:
        return 0.0

    item_to_idx = {i: idx for idx, i in enumerate(items)}
    precisions: List[float] = []
    val_limited = val_data[:ALS_EVAL_MAX_USERS]

    for user_id, heldout, train_items in val_limited:
        u_idx = user_idx.get(user_id)
        if u_idx is None:
            continue

        u_vec = model.user_factors[u_idx].astype(np.float32)
        scores = model.item_factors @ u_vec

        for ti in train_items:
            ti_idx = item_to_idx.get(ti)
            if ti_idx is not None:
                scores[ti_idx] = -np.inf

        top_k_idxs = np.argsort(-scores)[:k]
        top_k_items = {items[i] for i in top_k_idxs}
        hits = len(top_k_items & heldout)
        precisions.append(hits / k)

    return float(np.mean(precisions)) if precisions else 0.0


# ═══════════════════════════════════════════════════════
# Optuna objective
# ═══════════════════════════════════════════════════════

def _als_objective(
    trial: optuna.Trial,
    train_rows: List[Tuple[str, str, float, int]],
    val_data: List[Tuple[str, Set[str], Set[str]]],
    log_nested: bool = True,
) -> float:
    # ── Сетка гиперпараметров для implicit.als ──────────
    params = {
        "factors": trial.suggest_int("factors", 32, 256, log=True),
        "alpha": trial.suggest_float("alpha", 1.0, 100.0, log=True),
        "regularization": trial.suggest_float("regularization", 1e-2, 10.0, log=True),
        "iterations": trial.suggest_int("iterations", 10, 20),
    }
    # ── Специфичный для моей confidence-функции ────────
    hill_k = trial.suggest_float("hill_k", 0.5, 5.0)

    matrix, users, items, user_idx, _ = build_matrix(train_rows, hill_k)
    if matrix.nnz == 0:
        raise optuna.TrialPruned()

    t0 = time.time()
    model = AlternatingLeastSquares(
        factors=params["factors"],
        regularization=params["regularization"],
        iterations=params["iterations"],
        alpha=params["alpha"],
        random_state=42,
        calculate_training_loss=False,
    )
    model.fit(matrix, show_progress=False)
    fit_time = time.time() - t0

    precision = _evaluate_precision_at_k(model, items, user_idx, val_data, k=TOP_K_EVAL)

    if log_nested and mlflow.active_run() is not None:
        try:
            with mlflow.start_run(nested=True, run_name=f"als_trial_{trial.number}"):
                mlflow.log_params({**params, "hill_k": hill_k})
                mlflow.log_metrics({
                    "val_precision_at_10": precision,
                    "fit_time_sec": fit_time,
                    "n_users": len(users),
                    "n_items": len(items),
                    "matrix_nnz": int(matrix.nnz),
                })
        except Exception as e:
            LOGGER.warning(f"[als] Nested MLflow log failed: {e}")

    return precision


# ═══════════════════════════════════════════════════════
# MLflow pyfunc wrapper
# ═══════════════════════════════════════════════════════

class ALSWrapper(mlflow.pyfunc.PythonModel):
    def load_context(self, context):
        self.user_factors = np.load(context.artifacts["user_factors"])
        self.item_factors = np.load(context.artifacts["item_factors"])
        with open(context.artifacts["index_maps"], "r") as f:
            maps = json.load(f)
        self.users = maps["users"]
        self.items = maps["items"]
        self.user_idx = {u: i for i, u in enumerate(self.users)}
        self.item_idx = {i: j for j, i in enumerate(self.items)}

    def predict(self, context, model_input):
        scores = []
        for u, i in zip(model_input["user_id"], model_input["item_id"]):
            u_i = self.user_idx.get(str(u))
            i_i = self.item_idx.get(str(i))
            if u_i is None or i_i is None:
                scores.append(0.0)
            else:
                scores.append(float(np.dot(self.user_factors[u_i], self.item_factors[i_i])))
        return np.asarray(scores, dtype=np.float32)


def _log_als_to_mlflow(user_factors, item_factors, users, items):
    with tempfile.TemporaryDirectory() as tmpdir:
        uf_path = os.path.join(tmpdir, "user_factors.npy")
        if_path = os.path.join(tmpdir, "item_factors.npy")
        maps_path = os.path.join(tmpdir, "index_maps.json")

        np.save(uf_path, user_factors)
        np.save(if_path, item_factors)
        with open(maps_path, "w") as f:
            json.dump({"users": users, "items": items}, f)

        mlflow.pyfunc.log_model(
            artifact_path="als_model",
            python_model=ALSWrapper(),
            artifacts={
                "user_factors": uf_path,
                "item_factors": if_path,
                "index_maps": maps_path,
            },
            registered_model_name=REGS["ALS"]["name"],
            pip_requirements=["numpy", "pandas"],
        )


# ═══════════════════════════════════════════════════════
# Training
# ═══════════════════════════════════════════════════════

def train(pg) -> Dict:
    LOGGER.info("══════════ ALS TRAINING ══════════")

    rows = fetch_mart(pg)
    if not rows:
        LOGGER.warning("[als] mart пуст — пропускаем")
        return {}

    train_rows, val_data = _split_train_val(rows, ALS_HOLDOUT_FRAC)
    if not train_rows:
        LOGGER.warning("[als] после split нет train данных — пропускаем")
        return {}

    LOGGER.info(
        f"[als] data: total_rows={len(rows)}, train_rows={len(train_rows)}, "
        f"val_users={len(val_data)}"
    )

    # ── MLflow setup ────────────────────────────────────
    run = None
    client = None
    try:
        mlflow.set_tracking_uri(mlflow_config["TRACKING_URI"])
        client = MlflowClient(tracking_uri=mlflow_config["TRACKING_URI"])
        exp_id = _get_or_create_experiment(client, EXPS["ALS"]["name"])
        run = mlflow.start_run(
            experiment_id=exp_id,
            run_name=f"als_train_{int(time.time())}",
            tags={
                **EXPS["ALS"].get("tags", {}),
                "user": mlflow_config["USER"],
            },
        )
        LOGGER.info(
            f"[mlflow] run_id={run.info.run_id}, experiment_id={exp_id}"
        )
    except Exception as e:
        LOGGER.warning(f"[mlflow] недоступен: {e}. Обучение без логирования.")
        run = None
        client = None

    try:
        # ── Optuna ──────────────────────────────────────
        t_optuna = time.time()
        study = _get_or_create_study()
        LOGGER.info(
            f"[optuna] study '{study.study_name}': "
            f"existing trials={len(study.trials)}"
        )
        study.optimize(
            lambda t: _als_objective(t, train_rows, val_data, log_nested=True),
            n_trials=ALS_N_TRIALS,
            timeout=ALS_N_TRIALS * OPTUNA_TIMEOUT_PER_TRIAL,
            show_progress_bar=False,
        )
        optuna_time = time.time() - t_optuna

        best_params = dict(study.best_params)
        best_value = float(study.best_value)
        LOGGER.info(
            f"[optuna] best precision@10={best_value:.4f} "
            f"params={best_params} "
            f"({optuna_time:.1f}s, {ALS_N_TRIALS} trials)"
        )

        if run is not None:
            mlflow.log_metric("optuna_best_val_precision_at_10", best_value)
            mlflow.log_metric("optuna_time_sec", optuna_time)
            mlflow.log_params({f"best_{k}": v for k, v in best_params.items()})

        # ── Финальная модель на всех данных ─────────────
        matrix, users, items, user_idx, item_idx = build_matrix(
            rows, best_params["hill_k"]
        )
        if matrix.nnz == 0:
            LOGGER.warning("[als] пустая матрица — пропускаем финальную модель")
            return {}

        final_model = AlternatingLeastSquares(
            factors=best_params["factors"],
            regularization=best_params["regularization"],
            iterations=best_params["iterations"],
            alpha=best_params["alpha"],
            random_state=42,
            calculate_training_loss=True,
        )
        final_model.fit(matrix, show_progress=False)

        user_factors = final_model.user_factors.astype(np.float32)
        item_factors = final_model.item_factors.astype(np.float32)

        LOGGER.info(
            f"[als] final model: users={len(users)}, items={len(items)}, "
            f"matrix_nnz={int(matrix.nnz)}"
        )

        if run is not None:
            mlflow.log_params({
                "final_factors": best_params["factors"],
                "final_alpha": best_params["alpha"],
                "final_regularization": best_params["regularization"],
                "final_iterations": best_params["iterations"],
                "final_hill_k": best_params["hill_k"],
            })
            mlflow.log_metrics({
                "n_users": len(users),
                "n_items": len(items),
                "matrix_nnz": int(matrix.nnz),
            })

            try:
                _log_als_to_mlflow(user_factors, item_factors, users, items)
                version = _promote_model(client, REGS["ALS"]["name"], run.info.run_id)
                if version is not None:
                    mlflow.set_tag("als_model_version", version)
                LOGGER.info(
                    f"[mlflow] ALS registered (version={version}, run_id={run.info.run_id})"
                )
            except Exception as e:
                LOGGER.warning(f"[mlflow] log_model failed: {e}")

    finally:
        if run is not None:
            mlflow.end_run()

    LOGGER.info("══════════ ALS DONE ══════════")
    return {
        "model": final_model,
        "user_factors": user_factors,
        "item_factors": item_factors,
        "users": users,
        "items": items,
        "user_idx": user_idx,
        "item_idx": item_idx,
    }