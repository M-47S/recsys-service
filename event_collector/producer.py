from pika import BlockingConnection, ConnectionParameters
from .config import broker_config

connection = BlockingConnection(
    ConnectionParameters(
        host = broker_config.host,
        port = broker_config.port
    )
)

CHANNEL = connection.channel()
EXCHANGE_NAME = "RecSys"
BIND_KEY = "interacts"

# Объяляем маршрутизатор
CHANNEL.exchange_declare(
    exchange = EXCHANGE_NAME,
    exchange_type = "direct",
    durable = True 
)

# Объявляем очередь
CHANNEL.queue_declare(
    queue = "RecSys.interacts",
    durable = False
)

# Привязываем очередь 'RecSys.interacts' к маршрутизатору 'RecSys' по ключу 'interacts'
CHANNEL.queue_bind(
    exchange = EXCHANGE_NAME,
    queue = "RecSys.interacts",
    routing_key = BIND_KEY
)