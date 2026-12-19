# regular_pipeline/training/als.py

# Это фрагменты из старого проекта нужно переписать на условия нынешнего проекта + адаптировать версионирование mlflow

exp = CLIENT.get_experiment_by_name(name=EXPS["ALS"]["name"])

class ALSPyFunc(pyfunc.PythonModel): # Нужно переработать обертку, чтобы она не искала по FAISS - это из старого проекта
    """MLflow-обёртка: user_id → top-K adgroup_id."""

    def __init__(self, top_k: int = TOP_K, hnsw_threshold: int = 50000):
        self.top_k = top_k
        self.hnsw_threshold = hnsw_threshold
        self.user_id_to_idx = {}
        self.idx_to_item_id = np.array([])

    def load_context(self, context):
        from implicit.cpu.als import AlternatingLeastSquares as CPU_ALS

        self.als = CPU_ALS.load(context.artifacts["als_model"])
        
        mapping = np.load(context.artifacts["id_mapping"], allow_pickle=True).item()
        self.user_id_to_idx = mapping["user_id_to_idx"]
        self.idx_to_item_id = mapping["idx_to_item_id"]

        item_factors = np.ascontiguousarray(self.als.item_factors, dtype=np.float32)
        n_items = item_factors.shape[0]
        
        # Автовыбор: Flat для маленьких, HNSW для больших
        if n_items < self.hnsw_threshold:
            self.index = faiss.IndexFlatIP(item_factors.shape[1])
        else:
            self.index = faiss.IndexHNSWFlat(item_factors.shape[1], 32, faiss.METRIC_INNER_PRODUCT)
            self.index.hnsw.efSearch = max(64, self.top_k * 4) 
            
        self.index.add(item_factors)

    def predict(self, context, model_input, params=None):
        user_ids = np.asarray(model_input["user_id"]).astype(int)
        
        valid_uids = []
        valid_indices = []
        valid_positions = []
        
        # Инициализируем пустой результат
        results = [[] for _ in range(len(user_ids))]
        
        for i, uid in enumerate(user_ids):
            internal = self.user_id_to_idx.get(int(uid))
            if internal is not None:
                valid_uids.append(uid)
                valid_indices.append(internal)
                valid_positions.append(i)
                
        if not valid_indices:
            return results # Все пользователи холодные
        
        query_vectors = np.ascontiguousarray(self.als.user_factors[valid_indices], dtype=np.float32)
        
        k = min(self.top_k, self.index.ntotal)
        scores, I = self.index.search(query_vectors, k)
        
        for batch_idx, original_pos in enumerate(valid_positions):
            # I[batch_idx] - это внутренние индексы айтемов
            recs = self.idx_to_item_id[I[batch_idx]].tolist()
            results[original_pos] = recs
            
        return results
    
def _fit_model(params: Dict[str, Any]) -> ALSLike:
    model = AlternatingLeastSquares(**params, random_state=SEED)
    model.fit(DATA["Train"])
    return model


def _objective(trial: optuna.Trial) -> float:
    params = {
        "factors": trial.suggest_int("factors", 32, 256, log=True),
        "alpha": trial.suggest_float("alpha", 1.0, 100.0, log=True),
        "regularization": trial.suggest_float("regularization", 1e-2, 10.0, log=True),
        "iterations": trial.suggest_int("iterations", 10, 20),
    }
    model = _fit_model(params)
    item_factors = model.item_factors.astype(np.float32)

    # только пользователи, которые есть в train
    u2i = DATA["user_id_to_idx"]
    valid = [(uid, rels) for uid, rels in DATA["Test"].items() if uid in u2i]
    if not valid:
        return 0.0
    test_internal = np.array([u2i[uid] for uid, _ in valid])
    y_rels = [rels for _, rels in valid]

    y_recs_int = _search(item_factors, model.user_factors[test_internal], TOP_K)
    idx2item = DATA["idx_to_item_id"]
    y_recs = [[int(idx2item[i]) for i in row] for row in y_recs_int]

    return float(np.mean([
        EVAL_FUNCTION(rec, rel, TOP_K) for rec, rel in zip(y_recs, y_rels)
    ]))

def start_train():
    with mlflow.start_run(experiment_id=exp_id) as run:
    run_id = run.info.run_id
    start_time = datetime.now()
    
    # Тюним на сэмпле
    _, best_params = fials.start_train(
        train_set=train_als_sample,
        test_set=test_als_sample,
        user_id_to_idx=user_id_to_idx_sample,
        idx_to_item_id=idx_to_item_id_sample,
        n_trials=15, 
        verbose=True
    )
    end_time_tuning = datetime.now()
    
    print(f"\nЛучшие параметры: {best_params}")
    print("Обучаем финальную ALS на ВСЕХ данных...")
    
    # --- 3. ОБУЧЕНИЕ НА ПОЛНЫХ ДАННЫХ ---
    from implicit.als import AlternatingLeastSquares
    
    final_als = AlternatingLeastSquares(**best_params, random_state=ALS_SEED)
    final_als.fit(train_als)
    
    end_time = datetime.now()
    
        # --- 4. ОЦЕНКА НА СЭМПЛЕ TEST_ALS (БЫСТРО) ---
    import random
    num_users = 30000
    print(f"Оцениваем Recall на сэмпле из {num_users} пользователей...")
    
    y_recs = []
    y_rels = []
    item_factors = final_als.item_factors.astype(np.float32)
    
    sample_uids = random.sample(list(test_als.keys()), min(num_users, len(test_als)))
    
    for uid in sample_uids:
        rel_items = test_als[uid]
        internal_idx = user_id_to_idx.get(uid)
        if internal_idx is None:
            continue 
            
        scores = item_factors @ final_als.user_factors[internal_idx]
        k = min(ALS_TOP_K, scores.shape[0])
        top_internal_indices = np.argpartition(-scores, k - 1)[:k]
        top_internal_indices = top_internal_indices[np.argsort(-scores[top_internal_indices])]
        recs = idx_to_item_id[top_internal_indices].tolist()
        
        y_recs.append(recs)
        y_rels.append(rel_items)
        
    mean_recall = float(np.mean([user_recall(y_rel, y_rec, k=ALS_TOP_K) for y_rel, y_rec in zip(y_rels, y_recs)]))
    
    # --- 5. ЛОГИРОВАНИЕ ---
    mlflow.log_params(params=best_params)
    mlflow.log_metric(f"Recall_{ALS_TOP_K}", round(mean_recall, 4)) 
    
    als_path = "als_adgroup_model.npz"
    final_als.save(als_path)
    
    mapping_path = "adgroup_id_mapping.npy"
    np.save(mapping_path, {
        "user_id_to_idx": user_id_to_idx,
        "idx_to_item_id": idx_to_item_id
    }, allow_pickle=True)
    
    model_info = mlflow.pyfunc.log_model(
        artifact_path="model",
        python_model=fials.ALSPyFunc(top_k=ALS_TOP_K),
        artifacts={
            "als_model": als_path,
            "id_mapping": mapping_path 
        },
        registered_model_name=REGS["ALS"]["name"],
        tags={"Item_level": "adgroup_id",
              "Tuning time": end_time_tuning - start_time,
              "Training time": end_time - start_time}
    )
    
    os.remove(als_path)
    os.remove(mapping_path)
    
def start_train(
    train_set: csr_matrix,
    test_set: Dict[int, List[int]],
    user_id_to_idx: Dict[int, int],
    idx_to_item_id: np.ndarray,
    eval_func: Optional[Callable[[List[Any], List[Any], int], float]] = None,
    n_trials: int = 50,
    verbose: bool = False,
) -> Tuple[ALSLike, Dict[str, Any]]:
    global EVAL_FUNCTION, DATA
    EVAL_FUNCTION = eval_func or _recall
    DATA = {
        "Train": train_set,
        "Test": test_set,
        "user_id_to_idx": user_id_to_idx,
        "idx_to_item_id": idx_to_item_id,
    }
    np.random.seed(SEED)
    study = optuna.create_study(
        direction="maximize",
        sampler=optuna.samplers.TPESampler(seed=SEED),
    )
    study.optimize(_objective, n_trials=n_trials, show_progress_bar=verbose)
    LOGGER.info("best params=%s, best score=%.4f", study.best_params, study.best_value)
    return _fit_model(study.best_params), study.best_params