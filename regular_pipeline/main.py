
import mlflow
import datetime
import logging
from redis import Redis
from qdrant_client import QdrantClient
import psycopg2
from pika.channel import Channel
from pika import BlockingConnection, ConnectionParameters

from .config import *
from .training import ranking, als

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)

LOGGER = logging.getLogger(__name__)
REDIS_DB: Redis | None = None
QDRANT_DB: QdrantClient | None = None
PG_DB = None
BROKER: Channel | None = None


def prepare_mlflow():
    client = mlflow.MlflowClient(
    tracking_uri = mlflow_config["TRACKING_URI"],
    )

    for model in REGS.keys():
        try:
            client.create_registered_model(
                name = REGS[model]["name"], 
                tags = {"Created at": datetime.now(), "by": mlflow_config["USER"]}, 
                description = REGS[model]["description"]
            ) 
        except mlflow.exceptions.MlflowException as e:
            pass

def init_db():
    global REDIS_DB, QDRANT_DB, PG_DB, BROKER
    
    REDIS_DB = Redis()
    QDRANT_DB = QdrantClient()
    PG_DB = psycopg2.connect()
    BROKER = (
        BlockingConnection(
            ConnectionParameters(
                host = broker_config.host,
                port = broker_config.port
            )
        )
        .channel()
    )

def close_db():
    REDIS_DB.close()
    QDRANT_DB.close()
    PG_DB.close()
    BROKER.close()

def __process_task(data: dict): 
    LOGGER.info(f"[consumer] Обрабатываю задачу: {data}")
    # Здесь мы обновляем нашу PG_Таблицу
    
def __callback(ch, method, properties, body):
    try:
        data = body # Подразумевается, что продюсер передает просто словарь
        __process_task(data)
        ch.basic_ack(delivery_tag=method.delivery_tag)
        LOGGER.info(f"[consumer] Ack: {properties.message_id}")
        
    except Exception as e:
        # Постоянная ошибка (битые данные) — не возвращать, уйдёт в DLQ / удалится
        LOGGER.info(f"[consumer] Permanent error: {e} → не requeue")
        ch.basic_nack(delivery_tag=method.delivery_tag, requeue=False)
 
def prepare_broker(queue = BASIC_QUEUE):
    BROKER.queue_declare(
        queue = queue,
        durable = False
    )
    
    BROKER.basic_qos(
        prefetch_count = 1
    )
    
    BROKER.basic_consume(
        queue = queue,
        on_message_callback = __callback,
        auto_ack = False
    )

def start_train():
    # Здесь начинается процесс обучения моделей
    als.start_train()
    ranking.start_train()

if __name__ == "__main__":
    prepare_mlflow()
    init_db()
    prepare_broker()
    
    BROKER.start_consuming()
    
    start_train()
    
    BROKER.stop_consuming()
    
    close_db()