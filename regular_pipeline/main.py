# regular_pipeline/main.py

import json
import logging
import time
from datetime import datetime, timezone

import mlflow
import psycopg2
from mlflow.tracking import MlflowClient
from pika import BlockingConnection, ConnectionParameters
from pika.channel import Channel
from pika.exceptions import AMQPConnectionError
from qdrant_client import QdrantClient
from redis import Redis

from .config import (
    BASIC_QUEUE,
    EXPS,
    PG_DATABASE,
    PG_PASSWORD,
    PG_USER,
    REGS,
    TRAIN_INTERVAL,
    broker_config,
    mlflow_config,
    postgre_config,
    qdrant_config,
    redis_config,
)
from . import recs
from .training import als, ranking
from .training.exports import export_item_similarity, export_user_likes

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)

LOGGER = logging.getLogger(__name__)

REDIS_DB: Redis | None = None
QDRANT_DB: QdrantClient | None = None
PG_DB = None
BROKER: Channel | None = None

ACTION_MAP = {"like": 1, "dislike": -1}


# ═══════════════════════════════════════════════════════
# MLflow setup
# ═══════════════════════════════════════════════════════

def prepare_mlflow():
    """Идемпотентно создаёт эксперименты и зарегистрированные модели."""
    try:
        mlflow.set_tracking_uri(mlflow_config["TRACKING_URI"])
        client = MlflowClient(tracking_uri=mlflow_config["TRACKING_URI"])
    except Exception as e:
        LOGGER.warning(f"[mlflow] setup failed: {e}")
        return

    # ── Эксперименты ────────────────────────────────────
    for key, cfg in EXPS.items():
        try:
            exp = client.get_experiment_by_name(cfg["name"])
            if exp is None:
                exp_id = client.create_experiment(
                    name=cfg["name"],
                    artifact_location=mlflow_config["ARTIFACT_ROOT"],
                    tags=cfg.get("tags", {}),
                )
                LOGGER.info(
                    f"[mlflow] Created experiment '{cfg['name']}' "
                    f"(id={exp_id}, artifacts={mlflow_config['ARTIFACT_ROOT']})"
                )
            else:
                LOGGER.info(
                    f"[mlflow] Experiment '{cfg['name']}' already exists "
                    f"(id={exp.experiment_id})"
                )
        except Exception as e:
            LOGGER.warning(f"[mlflow] experiment error for '{cfg['name']}': {e}")

    # ── Модельные реестры ───────────────────────────────
    for key, cfg in REGS.items():
        try:
            client.create_registered_model(
                name=cfg["name"],
                tags={
                    "Created at": datetime.now(timezone.utc).isoformat(),
                    "by": mlflow_config["USER"],
                },
                description=cfg["description"],
            )
            LOGGER.info(f"[mlflow] Created model registry '{cfg['name']}'")
        except mlflow.exceptions.MlflowException:
            LOGGER.info(f"[mlflow] Model registry '{cfg['name']}' already exists")
        except Exception as e:
            LOGGER.warning(f"[mlflow] registry error for '{cfg['name']}': {e}")


# ═══════════════════════════════════════════════════════
# PostgreSQL schema
# ═══════════════════════════════════════════════════════

def _ensure_pg_schema():
    """Создаём таблицы actions/items и view mart (идемпотентно)."""
    with PG_DB.cursor() as cur:
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS actions (
                id BIGSERIAL PRIMARY KEY,
                user_id TEXT NOT NULL,
                item_id TEXT NOT NULL,
                action INTEGER NOT NULL CHECK (action IN (-1, 1)),
                ts TIMESTAMPTZ DEFAULT now(),
                UNIQUE (user_id, item_id, action)
            );
            """
        )
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS items (
                item_id TEXT PRIMARY KEY,
                genres TEXT[] DEFAULT '{}',
                created_at TIMESTAMPTZ DEFAULT now()
            );
            """
        )
        cur.execute("CREATE INDEX IF NOT EXISTS idx_actions_user ON actions(user_id);")
        cur.execute("CREATE INDEX IF NOT EXISTS idx_actions_item ON actions(item_id);")
        cur.execute("CREATE INDEX IF NOT EXISTS idx_actions_ts ON actions(ts);")
        cur.execute(
            """
            CREATE OR REPLACE VIEW mart AS
            SELECT
                user_id,
                item_id,
                AVG(action::float) AS mean_action,
                COUNT(*) AS views
            FROM actions
            GROUP BY user_id, item_id;
            """
        )
    PG_DB.commit()
    LOGGER.info("[pg] schema ensured (actions, items, mart view)")


# ═══════════════════════════════════════════════════════
# Connections
# ═══════════════════════════════════════════════════════

def init_db():
    global REDIS_DB, QDRANT_DB, PG_DB, BROKER

    REDIS_DB = Redis(
        host=redis_config.host,
        port=redis_config.port,
        db=0,
        decode_responses=True,
    )
    REDIS_DB.ping()
    LOGGER.info(f"[redis] connected: {redis_config.host}:{redis_config.port}")

    QDRANT_DB = QdrantClient(
        host=qdrant_config.host,
        port=qdrant_config.port,
    )
    QDRANT_DB.get_collections()
    LOGGER.info(f"[qdrant] connected: {qdrant_config.host}:{qdrant_config.port}")

    PG_DB = psycopg2.connect(
        host=postgre_config.host,
        port=postgre_config.port,
        user=PG_USER,
        password=PG_PASSWORD,
        dbname=PG_DATABASE,
    )
    PG_DB.autocommit = True
    _ensure_pg_schema()
    LOGGER.info(f"[pg] connected: {postgre_config.host}:{postgre_config.port}")

    connection = BlockingConnection(
        ConnectionParameters(
            host=broker_config.host,
            port=broker_config.port,
            heartbeat=0,                    
            blocked_connection_timeout=30, 
        )
    )
    BROKER = connection.channel()
    LOGGER.info(f"[rabbitmq] connected: {broker_config.host}:{broker_config.port}")


def close_db():
    global REDIS_DB, QDRANT_DB, PG_DB, BROKER
    for obj, name in (
        (REDIS_DB, "Redis"),
        (QDRANT_DB, "Qdrant"),
        (PG_DB, "PostgreSQL"),
    ):
        try:
            if obj:
                obj.close()
        except Exception as e:
            LOGGER.warning(f"[close] {name}: {e}")
    try:
        if BROKER and BROKER.connection.is_open:
            BROKER.connection.close()
    except Exception:
        pass
    LOGGER.info("[close] all connections closed")


# ═══════════════════════════════════════════════════════
# RabbitMQ consumer
# ═══════════════════════════════════════════════════════

def _process_task(data: dict) -> None:
    """Пишем пакет событий в actions: 'like' → 1, 'dislike' → -1."""
    user_id = data["user_id"]
    item_ids = data.get("item_ids", [])
    actions = data.get("actions", [])
    ts = data.get("timestamp", time.time())

    with PG_DB.cursor() as cur:
        for item_id, action_str in zip(item_ids, actions):
            action_int = ACTION_MAP.get(action_str)
            if action_int is None:
                LOGGER.warning(f"[consumer] unknown action '{action_str}', skipping")
                continue
            cur.execute(
                """
                INSERT INTO actions (user_id, item_id, action, ts)
                VALUES (%s, %s, %s, to_timestamp(%s))
                ON CONFLICT (user_id, item_id, action) DO NOTHING
                """,
                (user_id, item_id, action_int, ts),
            )
    PG_DB.commit()


def __callback(ch, method, properties, body):
    try:
        data = json.loads(body.decode("utf-8"))
        LOGGER.info(
            f"[consumer] received: user={data.get('user_id')}, "
            f"n={len(data.get('item_ids', []))}"
        )
        _process_task(data)
        ch.basic_ack(delivery_tag=method.delivery_tag)
    except json.JSONDecodeError as e:
        LOGGER.error(f"[consumer] bad JSON: {e}")
        ch.basic_nack(delivery_tag=method.delivery_tag, requeue=False)
    except Exception as e:
        LOGGER.error(f"[consumer] permanent error: {e}")
        ch.basic_nack(delivery_tag=method.delivery_tag, requeue=False)


def prepare_broker(queue: str = BASIC_QUEUE):
    BROKER.queue_declare(queue=queue, durable=True)
    BROKER.basic_qos(prefetch_count=10)
    BROKER.basic_consume(
        queue=queue,
        on_message_callback=__callback,
        auto_ack=False,
    )
    LOGGER.info(f"[consumer] consuming from queue '{queue}'")


# ═══════════════════════════════════════════════════════
# Training
# ═══════════════════════════════════════════════════════

def start_train() -> None:
  t0 = time.time()
  LOGGER.info("### Training cycle started ###")

  try:
      als_result = als.train(PG_DB)
      if not als_result:
          LOGGER.warning("[train] ALS returned no result — skip ranker & recs")
          return

      ranker_result = None
      try:
          ranker_result = ranking.train(PG_DB, als_result)
      except Exception as e:
          LOGGER.warning(f"[train] ranker failed: {e}. Using ALS-only recs.")

      recs.generate_and_cache(PG_DB, REDIS_DB, als_result, ranker_result)

      # ── экспорт похожих товаров и лайков в Redis ──────────────────
      try:
          n_sim = export_item_similarity(als_result, REDIS_DB)
          n_likes = export_user_likes(PG_DB, REDIS_DB)
          LOGGER.info(f"[exports] similar:{n_sim} items, likes:{n_likes} users")
      except Exception as e:
          LOGGER.warning(f"[exports] failed: {e}")

  except Exception as e:
      LOGGER.exception(f"[train] training cycle failed: {e}")
  finally:
      LOGGER.info(f"### Training cycle done in {time.time() - t0:.2f}s ###")


def main_loop():
    LOGGER.info("Pipeline main loop started")
    last_train = time.time()

    while True:
        try:
            # Неблокирующее чтение сообщений (до 1 сек за раз)
            BROKER.connection.process_data_events(time_limit=1)
        except KeyboardInterrupt:
            LOGGER.info("[loop] interrupted by user")
            break
        except AMQPConnectionError as e:
            LOGGER.error(f"[loop] RabbitMQ connection lost: {e}. Reconnecting...")
            time.sleep(5)
            try:
                init_db()
                prepare_broker()
                LOGGER.info("[loop] reconnected to RabbitMQ")
            except Exception as ex:
                LOGGER.error(f"[loop] reconnect failed: {ex}")
            continue
        except Exception as e:
            LOGGER.error(f"[loop] consumer loop error: {e}", exc_info=True)
            time.sleep(1)
            continue

        # Проверка расписания обучения
        if time.time() - last_train >= TRAIN_INTERVAL:
            start_train()
            last_train = time.time()


# ═══════════════════════════════════════════════════════
# Entry point
# ═══════════════════════════════════════════════════════

if __name__ == "__main__":
    prepare_mlflow()
    init_db()
    prepare_broker()

    try:
        main_loop()
    finally:
        close_db()