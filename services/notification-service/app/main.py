"""notification-service

- consumes BookingCreated / BookingCancelled from RabbitMQ (queue notification-service.bookings)
- "sends" the notification: e-mail is simulated, it is logged and stored in DynamoDB
- GET /api/v1/notifications shows the logged-in user's notifications

The booking request does not wait for any of this, so a slow or broken
e-mail provider cannot make booking slower or fail it.
"""
import logging
import threading
from contextlib import asynccontextmanager
from datetime import datetime, timezone

import boto3
from boto3.dynamodb.conditions import Key
from botocore.exceptions import ClientError
from fastapi import Depends, FastAPI, Request
from fastapi.openapi.docs import get_swagger_ui_html
from fastapi.responses import JSONResponse, PlainTextResponse

from . import config, messaging, metrics
from .auth import User, require_user
from .errors import ApiError

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
logging.getLogger("pika").setLevel(logging.WARNING)
log = logging.getLogger("notification-service")

table = boto3.resource("dynamodb", region_name=config.AWS_REGION).Table(config.NOTIFICATIONS_TABLE)

TEXTS = {
    "BookingCreated": "Your booking {booking_id} for {event_name} ({quantity} x {category_name}) is confirmed. "
                      "Total: {total_price} TRY.",
    "BookingCancelled": "Your booking {booking_id} for {event_name} was cancelled. The tickets were released.",
}


def handle_booking_message(message):
    event_type = message["type"]
    data = message["data"]
    req = message.get("correlation_id")
    if config.NOTIFICATION_FAIL:
        raise RuntimeError("simulated e-mail provider outage")

    item = {
        "user_id": data["user_id"],
        "notification_id": f"{event_type}#{data['booking_id']}",
        "type": event_type,
        "booking_id": data["booking_id"],
        "channel": "email (simulated)",
        "to": data["user_email"],
        "text": TEXTS[event_type].format(**data),
        "created_at": datetime.now(timezone.utc).isoformat(),
        "correlation_id": req or "-",
    }
    try:
        # the key is type + booking id, so the same message twice cannot create two notifications
        table.put_item(Item=item, ConditionExpression="attribute_not_exists(notification_id)")
    except ClientError as e:
        if e.response["Error"]["Code"] == "ConditionalCheckFailedException":
            metrics.inc("notifications_duplicate_total")
            log.info("duplicate %s for %s skipped req=%s", event_type, data["booking_id"], req)
            return
        raise
    metrics.inc("notifications_sent_total")
    log.info("SIMULATED EMAIL to %s: %s req=%s", item["to"], item["text"], req)


def start_consumer():
    thread = threading.Thread(
        target=messaging.consume,
        args=("notification-service.bookings", ["booking.created", "booking.cancelled"], handle_booking_message),
        daemon=True,
    )
    thread.start()


@asynccontextmanager
async def lifespan(app):
    start_consumer()
    yield


app = FastAPI(title="Notification Service API", version="1.0.0", lifespan=lifespan, docs_url=None,
              servers=[{"url": "/", "description": "API Gateway"}])


@app.exception_handler(ApiError)
def api_error(request: Request, exc: ApiError):
    return JSONResponse({"error": {"code": exc.code, "message": exc.message}}, status_code=exc.status)


@app.get("/api/v1/notifications", tags=["notifications"], summary="My notifications (newest first)")
def my_notifications(user: User = Depends(require_user)):
    items = table.query(KeyConditionExpression=Key("user_id").eq(user.id))["Items"]
    items.sort(key=lambda n: n["created_at"], reverse=True)
    return {"items": [{k: v for k, v in n.items() if k != "user_id"} for n in items[:50]]}


@app.get("/health", include_in_schema=False)
def health():
    return {"status": "ok", "service": "notification-service", "fail_mode": config.NOTIFICATION_FAIL}


@app.get("/metrics", include_in_schema=False)
def show_metrics():
    return PlainTextResponse(metrics.render())


@app.get("/docs", include_in_schema=False)
def swagger():
    return get_swagger_ui_html(openapi_url="openapi.json", title="Notification Service API")
