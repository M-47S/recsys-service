# event_collector/producer.py

from pika import BlockingConnection, ConnectionParameters
from pika.channel import Channel
from .config import broker_config

EXCHANGE_NAME = "RecSys"
BIND_KEY = "interacts"
QUEUE_NAME = "RecSys.interacts"


def create_channel() -> Channel:
    """Создаёт канал RabbitMQ"""
    connection = BlockingConnection(
        ConnectionParameters(
            host=broker_config.host,
            port=broker_config.port,
            heartbeat=0,                   
            blocked_connection_timeout=30,
        )
    )
    channel = connection.channel()

    channel.exchange_declare(
        exchange=EXCHANGE_NAME,
        exchange_type="direct",
        durable=True,
    )
    channel.queue_declare(
        queue=QUEUE_NAME,
        durable=True,
    )
    channel.queue_bind(
        exchange=EXCHANGE_NAME,
        queue=QUEUE_NAME,
        routing_key=BIND_KEY,
    )
    return channel