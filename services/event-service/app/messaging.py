"""RabbitMQ publishing and consuming.

Every message is JSON: {"message_id", "type", "occurred_at", "data"}.
All business events go to the topic exchange "ticketing".
Failed messages are retried 3 times, then moved to a dead-letter queue.
"""
import json
import logging
import threading
import time
import uuid
from datetime import datetime, timezone

import pika

from . import config, metrics

log = logging.getLogger("messaging")

EXCHANGE = "ticketing"
DLX = "ticketing.dlx"
MAX_RETRIES = 3


def connect():
    params = pika.URLParameters(config.RABBITMQ_URL)
    params.heartbeat = 30
    return pika.BlockingConnection(params)


def declare_queue(channel, queue, routing_keys):
    channel.exchange_declare(EXCHANGE, exchange_type="topic", durable=True)
    channel.exchange_declare(DLX, exchange_type="direct", durable=True)
    channel.queue_declare(queue + ".dlq", durable=True)
    channel.queue_bind(queue + ".dlq", DLX, routing_key=queue)
    channel.queue_declare(queue, durable=True, arguments={
        "x-dead-letter-exchange": DLX,
        "x-dead-letter-routing-key": queue,
    })
    for key in routing_keys:
        channel.queue_bind(queue, EXCHANGE, routing_key=key)


class Publisher:
    """One shared connection; a lock keeps it safe for FastAPI's worker threads."""

    def __init__(self):
        self.lock = threading.Lock()
        self.connection = None
        self.channel = None

    def _open(self):
        self.connection = connect()
        self.channel = self.connection.channel()
        self.channel.exchange_declare(EXCHANGE, exchange_type="topic", durable=True)
        self.channel.confirm_delivery()

    def publish(self, routing_key, event_type, data):
        message = {
            "message_id": str(uuid.uuid4()),
            "type": event_type,
            "occurred_at": datetime.now(timezone.utc).isoformat(),
            "data": data,
        }
        body = json.dumps(message, default=str)
        with self.lock:
            for attempt in (1, 2):
                try:
                    if self.connection is None or self.connection.is_closed:
                        self._open()
                    self.channel.basic_publish(
                        EXCHANGE, routing_key, body,
                        properties=pika.BasicProperties(delivery_mode=2, content_type="application/json",
                                                        message_id=message["message_id"]),
                    )
                    metrics.inc("messages_published_total")
                    log.info("published %s %s", event_type, message["message_id"])
                    return True
                except Exception as e:
                    log.warning("publish attempt %s failed: %s", attempt, e)
                    self.connection = None
        metrics.inc("messages_publish_failed_total")
        log.error("could not publish %s for %s", event_type, data)
        return False


publisher = Publisher()


def consume(queue, routing_keys, handler):
    """Blocking consume loop. handler(message_dict) raises on failure."""
    while True:
        try:
            connection = connect()
            channel = connection.channel()
            declare_queue(channel, queue, routing_keys)
            channel.basic_qos(prefetch_count=10)

            def on_message(ch, method, props, body):
                retries = (props.headers or {}).get("x-retry", 0)
                try:
                    message = json.loads(body)
                    handler(message)
                    ch.basic_ack(method.delivery_tag)
                    metrics.inc("messages_consumed_total")
                except Exception as e:
                    metrics.inc("messages_failed_total")
                    if retries < MAX_RETRIES:
                        log.warning("message failed (try %s), retrying: %s", retries + 1, e)
                        time.sleep(1)
                        ch.basic_publish("", queue, body, properties=pika.BasicProperties(
                            delivery_mode=2, headers={"x-retry": retries + 1}, message_id=props.message_id))
                        ch.basic_ack(method.delivery_tag)
                    else:
                        log.error("message failed %s times, sent to %s.dlq: %s", MAX_RETRIES + 1, queue, e)
                        ch.basic_nack(method.delivery_tag, requeue=False)

            channel.basic_consume(queue, on_message)
            log.info("consuming %s", queue)
            channel.start_consuming()
        except pika.exceptions.AMQPConnectionError as e:
            log.warning("rabbitmq connection lost, reconnecting in 5s: %s", e)
            time.sleep(5)
