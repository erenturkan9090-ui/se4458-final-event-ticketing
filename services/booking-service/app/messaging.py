"""Publishes booking events to RabbitMQ (topic exchange "ticketing").

Message: {"message_id", "type", "occurred_at", "correlation_id", "data"}.
correlation_id is the X-Request-Id of the HTTP request, so one booking
can be followed from nginx to the notification logs.
"""
import json
import logging
import threading
import uuid
from datetime import datetime, timezone

import pika

from . import config, metrics

log = logging.getLogger("messaging")

EXCHANGE = "ticketing"


class Publisher:
    def __init__(self):
        self.lock = threading.Lock()
        self.connection = None
        self.channel = None

    def _open(self):
        params = pika.URLParameters(config.RABBITMQ_URL)
        params.heartbeat = 30
        self.connection = pika.BlockingConnection(params)
        self.channel = self.connection.channel()
        self.channel.exchange_declare(EXCHANGE, exchange_type="topic", durable=True)
        self.channel.confirm_delivery()

    def publish(self, routing_key, event_type, data, correlation_id=None):
        message = {
            "message_id": str(uuid.uuid4()),
            "type": event_type,
            "occurred_at": datetime.now(timezone.utc).isoformat(),
            "correlation_id": correlation_id,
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
                                                        message_id=message["message_id"],
                                                        correlation_id=correlation_id),
                    )
                    metrics.inc("messages_published_total")
                    log.info("published %s %s req=%s", event_type, message["message_id"], correlation_id)
                    return True
                except Exception as e:
                    log.warning("publish attempt %s failed: %s", attempt, e)
                    self.connection = None
        metrics.inc("messages_publish_failed_total")
        log.error("could not publish %s req=%s data=%s", event_type, correlation_id, data)
        return False


publisher = Publisher()
