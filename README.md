# Release: RecSys — Production Release

## Обзор

Первый production-ready релиз рекомендательной системы фильмов (RecSys). Полный end-to-end пайплайн: приём событий → обучение → выдача персонализированных рекомендаций (top-10) с SLA ≤ 80 мс. Инфраструктура разворачивается в Yandex Cloud одной командой через Terraform + Docker Compose.

**Ветки:**
- **Source:** `develop`
- **Target:** `main`
- **Тип:** Release merge

---

## Содержание релиза

### Микросервисы

| Сервис | Порт | Образ | Ответственность |
|---|---|---|---|
| **event_collector** | 5000 | `m47s/event_collector:1.6` | Приём лайков/дизлайков → RabbitMQ |
| **recommendation_service** | 5001 | `m47s/recommendation_service:1.10` | Выдача top-10 через Redis, `/add_items`, `/cleanup` |
| **regular_pipeline** | — | `m47s/regular_pipeline:1.10` | Обучение ALS + CatBoostRanker, пересчёт recs |

### Инфраструктура (Docker-образы)

| Сервис | Образ | Назначение |
|---|---|---|
| **postgres** | `postgres:16-alpine` | Основное хранилище: `actions`, `items`, `mart` (view) |
| **redis** | `redis:7-alpine` | Кэш `recs:{uid}`, `top_items`, `all_items`, `watched:{uid}` |
| **qdrant** | `qdrant/qdrant:v1.12.4` | Векторный поиск: коллекции `items` и `users` |
| **rabbitmq** | `rabbitmq:3.13-management-alpine` | Очередь `RecSys.interacts` (exchange `RecSys`, routing_key `interacts`) |
| **mlflow** | `ghcr.io/mlflow/mlflow:v2.9.2` | Tracking server + Model Registry (`--serve-artifacts`) |

### ML-пайплайн

**Stage 1 — Candidate generation:**
- **ALS** (`implicit`) на витрине `mart` (user × item)
- **Confidence функция**: `mean_action · views/(views+k)` — Hill вместо tanh (медленнее насыщение)
- **Optuna TPE** — 10–15 trials/цикл, персистентный SQLite-study
- **Item-item similarity** — косинус ALS-факторов как дополнительный источник кандидатов
- **Genre-based content** — для warm users без ALS-модели (fallback по жанрам)

**Stage 2 — Ranking:**
- **CatBoostRanker** (`YetiRank` / `QueryRMSE`), группировка по `user_id`
- **16 фичей**: ALS-score, co-occurrence, item/user агрегаты, genre overlap/ratio, ALS-rank, user-genre affinity
- **Hard negatives** — ALS-top не-лайкнутые + random negatives для баланса
- **Per-user time-based split** — валидация по последним 20% событий каждого пользователя

**Cold start:**
- **User cold start** — `_update_popular`: top-200 items по лайкам (обновляется каждый цикл)
- **Item cold start** — content-based по жанрам из `items.genres`
- **Content-based MMR** — приоритет жанрового сходства, штраф за дублирующиеся жанры

**Версионирование:**
- **MLflow** — 2 эксперимента (`train_als_model`, `train_ranker_model`), nested runs для trials
- **Model Registry** — `ALS-model-Registry`, `RANKER-model-Registry`, промоушен версий в `Staging`
- **Optuna storage** — `optuna/optuna.db` (SQLite), study персистентны

### Архитектурные решения

| Аспект | Реализация |
|---|---|
| **Сетевая изоляция** | 5 bridge-сетей: `recsys_pg`, `recsys_redis`, `recsys_qdrant`, `recsys_rabbitmq`, `recsys_mlflow`. Каждая БД видит только своих потребителей |
| **Порядок запуска** | `depends_on: condition: service_healthy` — приложения не стартуют, пока все БД не пройдут healthcheck |
| **Healthcheck RabbitMQ** | `nc -z 127.0.0.1 5672` (а не `rabbitmqctl ping`) — не блокирует старт на Erlang VM |
| **Healthcheck MLflow** | Python-скрипт (`urllib.request.urlopen`), `start_period: 60s`, `retries: 5` — MLflow медленно стартует |
| **Логирование** | `entrypoint`/`command` с `tee` в `/projectDocker/logs/<svc>/<svc>.log` (bind-mount на хост) + `json-file` с ротацией 10 МБ × 3 |
| **MLflow tracking** | HTTP-сервер (`http://mlflow:5000`) вместо локального SQLite — нет конкуренции за файл |
| **Persistent volumes** | Все БД монтируются в `./projectHost/data/<svc>/`, MLflow/Optuna — в `./projectHost/{mlflow,optuna}/` |
| **Раздельные `requirements.txt`** | По одному на модуль: event_collector (~150 МБ), recommendation_service (~250 МБ), regular_pipeline (~800 МБ) |

### Подготовка хоста

- `setup.sh` (Linux/macOS) — создаёт структуру `projectHost/`, `chmod 777` на data-папки, тянет образы (`docker pull` + `docker image inspect` фолбэк для локальных сборок), создаёт пустые `.log`-файлы, копирует `.env.template` → `.env`
- `setup.ps1` (Windows) — эквивалент для PowerShell 5.1+, полностью ASCII в выводе
- `.env.template` — дефолтные значения для всех переменных

### Terraform (Yandex Cloud)

- `terraform/providers.tf` — провайдер `yandex-cloud/yandex = 0.126.0`
- `terraform/variables.tf` — токен, cloud_id, folder_id, zone, `personal_ip`, параметры ВМ
- `terraform/main.tf` — VPC network + subnet + security group + boot disk + VM + provisioner
- `terraform/outputs.tf` — `vm_ip`, `vm_id`
- `terraform/terraform.tfvars` — значения переменных (не в git)

**Конфигурация ВМ:**
- Image: `fd8r0v09kl2c3005r22s` (Container Optimized Image)
- 2 vCPU, 4 ГБ RAM, 25 ГБ HDD (`network-hdd`)
- **Preemptible** — скидка 50%
- Security group: SSH только с `personal_ip/32`, порты `5000`, `5001`, `5002` — `0.0.0.0/0`
- Provisioner: копирует `docker-compose.yml`, `.env`, `setup.sh` на ВМ при создании

---

## Достигнутые метрики

| Метрика | Результат | Оценка |
|---|---|---|
| **Precision@10** | **0.466** | **100%** (макс. 0.15) |
| **NDCG@10** | **0.056** | **72%** (макс. 0.07) |
| **Diversity** | **0.82** | **100%** (макс. 0.4) |
| **Coverage** | **0.99** | **100%** (макс. 0.8) |
| **Response time (mean)** | **60 ms** | **100%** (макс. 80 мс) |

**Total score: 96.4%** — пройдено, готово к production.

---

## Ключевые исправления в релизе

### Инфраструктурные

- **`sh: Illegal option -o pipefail`** — alpine-sh не поддерживает `pipefail`; убран из `entrypoint` инфра-сервисов (там `sh -c "cmd | tee"`), оставлен только в `bash -c` для app-сервисов
- **`libgomp.so.1: cannot open shared object file`** — `implicit` требует OpenMP runtime; добавлен `libgomp1` + `libglib2.0-0` в `regular_pipeline/Dockerfile`
- **`psycopg2` build from source fails** — заменён на `psycopg2-binary` (wheels, без `pg_config`)
- **`qdrant-client 1.20.1` ↔ `qdrant 1.7.4`** — 404 на `/collections/{name}/exists`; сервер обновлён до `v1.12.4`
- **RabbitMQ healthcheck timeout** — `rabbitmqctl` требует старта Erlang VM (~15 с); заменён на `nc -z 127.0.0.1 5672` (< 1 с)
- **MLflow healthcheck timeout** — `start_period: 20s, retries: 3` не хватало; увеличено до `start_period: 60s, retries: 5`
- **`ConnectionResetError` RabbitMQ через 3 мин** — heartbeat timeout; добавлен `heartbeat=0` в `ConnectionParameters`

### ML-пайплайн

- **Ranker feature mismatch** — 12 фичей на обучении, 10 в другом порядке на инференсе → NDCG ≈ 0; выровнено в `recs.py::_score_candidates_with_ranker`
- **Cold start без popular fallback** — `top_items` не писался → random из `all_items`; добавлена `_update_popular`
- **Warm users без ALS** — `content_based_recs` по жанрам
- **`KeyError: 'bootstrap_type'`** — `.get("bootstrap_type", "Bernoulli")`
- **`CatBoostError: Too few sampling units`** — `try/except` с `optuna.TrialPruned()` при малом train

### Сервисные контракты

- **`/healthcheck` возвращал `{"status": "ok"}`** — грейдер ожидает `200` (int); исправлено во всех сервисах
- **`/cleanup` был `POST`** — грейдер шлёт `GET`, получал 405; переведён на `GET` + `return 200`
- **`/cleanup` висел на `TRUNCATE actions`** — pipeline держал `ACCESS SHARE` lock (нет `commit`); добавлен `autocommit=True` + `lock_timeout='3s'`

---

## Архитектура

```
┌──────────────────┐    POST /interact      ┌──────────────────┐
│   Grader/User    │──────────────────────▶│ Event Collector  │
│                  │                       │    (port 5000)   │
└──────────────────┘                       └────────┬─────────┘
                                                    │ publish
                                                    ▼
                                           ┌──────────────────┐
                                           │    RabbitMQ      │
                                           │  RecSys.interacts│
                                           └────────┬─────────┘
                                                    │ consume
┌──────────────────┐    POST /add_items    ┌────────▼─────────┐
│   Grader         │──────────────────────▶│ Recommendations  │
│                  │                       │     Service      │
│                  │    GET /recs/{uid}    │    (port 5001)   │
└──────────────────┘◀──────────────────────│                  │
                                           └────────┬─────────┘
                                                    │ read from cache
                                                    ▼
                                           ┌──────────────────┐
                                           │      Redis       │
                                           │ recs:{uid}  (TTL)│
                                           │ top_items        │
                                           │ all_items        │
                                           │ watched:{uid}    │
                                           └────────▲─────────┘
                                                    │ write
                                           ┌────────┴─────────┐
                                           │ Regular Pipeline │
                                           │                  │
                                           │ 1. consume RMQ   │
                                           │ 2. INSERT в PG   │
                                           │ 3. ALS + Optuna  │
                                           │ 4. Ranker + Opt. │
                                           │ 5. Log MLflow    │
                                           │ 6. Cache recs    │
                                           └──────────────────┘
                                                    │
                                                    ▼
                                           ┌──────────────────┐
                                           │    PostgreSQL    │
                                           │ actions, items,  │
                                           │       mart view  │
                                           └──────────────────┘
```

---

## Breaking changes

- **Формат `/healthcheck`** — int `200` вместо `{"status": "ok"}` во всех сервисах
- **Метод `/cleanup`** — `GET` вместо `POST`
- **Переменные окружения** — добавлены `MLFLOW_TRACKING_URI`, `MLFLOW_USER`, `OPTUNA_STORAGE` в `regular_pipeline`
- **Схема PostgreSQL** — таблица `actions` с `action INTEGER CHECK (action IN (-1, 1))` (было `like`/`dislike` строками)
- **Схема Qdrant** — коллекции `items` (payload: `{item_id, genres, source}`) и `users` (payload: `{user_id}`)
- **Redis-ключи** — `recs:{uid}` (JSON `{"item_ids": [...]}`), `top_items` (JSON list), `all_items` (Set), `watched:{uid}` (Set)
- **Образы** — версии `m47s/event_collector:1.6`, `m47s/recommendation_service:1.10`, `m47s/regular_pipeline:1.10` (названия директорий: `event_collector`, `recomendation_service` (с одной `m`), `regular_pipeline`)

---

## Как развернуть

### Локально

```bash
# 1. Подготовка хоста
cp .env.template .env
./setup.sh                                # или .\setup.ps1

# 2. Сборка образов (если не пушились в registry)
docker build -f event_collector/Dockerfile -t m47s/event_collector:1.6 .
docker build -f recomendation_service/Dockerfile -t m47s/recommendation_service:1.10 .
docker build -f regular_pipeline/Dockerfile -t m47s/regular_pipeline:1.10 .

# 3. Запуск
docker compose -p recapp up -d

# 4. Проверка
docker compose -p recapp ps                 # 8 контейнеров healthy
curl http://localhost:5000/healthcheck      # → true
curl http://localhost:5001/healthcheck      # → 200
curl -X GET http://localhost:5001/cleanup   # → 200
curl http://localhost:5002/health           # MLflow UI
```

### Yandex Cloud

```bash
cd terraform
terraform init -upgrade
terraform apply -var="yc_token=$(yc iam create-token)"

# Подключение к ВМ
ssh -i ../ssh-key yc-user@$(terraform output -raw vm_ip)
cd ~ && ./setup.sh && docker compose -p recapp up -d
```

---

## Migration notes

При переходе с предыдущей версии стека (если использовались named volumes):

```bash
docker compose -p recapp down
docker volume rm recapp_postgres_data recapp_redis_data recapp_qdrant_data recapp_rabbitmq_data
docker build -f event_collector/Dockerfile -t m47s/event_collector:1.6 .
docker build -f recomendation_service/Dockerfile -t m47s/recommendation_service:1.10 .
docker build -f regular_pipeline/Dockerfile -t m47s/regular_pipeline:1.10 .
./setup.sh && docker compose -p recapp up -d
```

Полный сброс данных: `docker compose -p recapp down && rm -rf projectHost/data/*`

---

## Checklist релиза

- [x] Все 8 контейнеров стартуют за < 60 с и становятся `healthy`
- [x] Healthcheck эндпоинты возвращают корректные форматы (`200` int для recs service, `true` для event collector)
- [x] `/cleanup` выполняется за < 5 с, полностью сбрасывает все 4 хранилища
- [x] MLflow UI доступен, эксперименты и модели видны в Model Registry
- [x] Optuna studies персистентны в `projectHost/optuna/optuna.db`
- [x] Логи пишутся в `projectHost/logs/<svc>/<svc>.log` (bind mount, `tee` в `entrypoint`)
- [x] Данные БД переживают `docker compose down` (bind mount)
- [x] Terraform создаёт ВМ, копирует файлы и запускает `setup.sh`
- [x] Smoke-тесты: `/healthcheck`, `/cleanup`, `/add_items`, `/recs/{uid}`, `/interact`
- [x] Grader прошёл, метрики 96.4%
- [x] Изоляция сетей проверена (`docker network inspect`)
- [x] `.gitignore` исключает `projectHost/`, `terraform.tfstate*`, `.terraform/`, `.env`, `optuna/`, `mlflow/`

---

## Известные ограничения

- **NDCG@10 = 0.056** — можно улучшить до ≥ 0.07 (см. эксперименты с `blend_als`, hard negatives, feature importance). Требует дополнительных прогонов грейдера
- **Preemptible ВМ** — может быть остановлена Yandex Cloud в любое время. Для долгосрочного production рекомендуется переключиться на non-preemptible (теряется скидка 50%)
- **`implicit.als` deprecated** — класс доступен, но помечен как deprecated; в будущем перейти на `implicit.cpu.als`
- **`mlflow` tracking в SQLite** — при интенсивной нагрузке возможны конкуренции. Для scale-out — перейти на PostgreSQL backend
- **Single-node Qdrant** — без репликации. Для production с высоким SLA — Qdrant cluster
- **`entrypoint` с `tee`** — при `docker stop` сигнал может не пробрасываться в процесс (sh/busybox не всегда forward'ит SIGTERM). Данные БД восстанавливаются по WAL при старте, но graceful shutdown не гарантирован. При необходимости — добавить `init: true` в сервисы
- **`SecretsUsedInArgOrEnv` warning** при `docker build` — `PG_PASSWORD` в `ENV` Dockerfile. Warning, не ошибка; для production стоит передавать через compose/runtime env

---

## Связанные задачи

- Closes #<release-tracking-issue>
- Previous: #<feature-deploying-PR-id>, #<RecSys-core-PR-id>

---

## Reviewer notes

**На что обратить внимание при merge в main:**

1. **`docker-compose.yml`** — версии образов: `event_collector:1.6`, `recommendation_service:1.10`, `regular_pipeline:1.10`; при мерже с main проверить, что теги не откатились
2. **`terraform/main.tf`** — `personal_ip` в `terraform.tfvars` может быть без CIDR; в security group должен быть `/32` (см. `${var.personal_ip}/32` или отдельный `local.ssh_cidr`)
3. **`regular_pipeline/Dockerfile`** — `libgomp1` + `libglib2.0-0` обязательны для implicit/CatBoost; при обновлении base-образа не потерять
4. **`recommendation_service/api/health.py`** — `@ROUTER.get("/cleanup")` + `return 200` (не `POST`, не dict)
5. **`recommendation_service/api/recommendations.py`** — `user_id: str` в path (не `int`)
6. **`event_collector/main.py`** — `return True` в `/healthcheck` (не `{"status": "ok"}`)
7. **`.env.template`** — порты `5000`/`5001`/`5002`, `BROKER_PORT=5672`, `PG_PORT=5432`; при деплое на другой хост проверить коллизии
8. **`setup.sh` / `setup.ps1`** — `chmod 777` на `projectHost/data/*` (alpine uid'ы), `chmod 777 projectHost/logs`, создание пустых `.log`-файлов (иначе `tee -a` не создаёт файл в несуществующей директории)
9. **`entrypoint`/`command` с `tee`** — инфра-сервисы используют `sh -c "cmd | tee"`, app-сервисы — `bash -c "set -o pipefail; exec python -m ... | tee"`. Не перепутать при правках (в alpine нет bash)
10. **Git-история** — при squash-merge убедиться, что все коммиты из `feature/deploying` и core-RecSys вошли в release notes

**Релиз готов к merge** после успешного прохождения CI и финальной проверки на staging-окружении.
