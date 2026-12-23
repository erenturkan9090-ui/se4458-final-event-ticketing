import os

AWS_REGION = os.environ.get("AWS_REGION", "eu-north-1")
RABBITMQ_URL = os.environ.get("RABBITMQ_URL", "amqp://guest:guest@localhost:5672/")
EVENT_SERVICE_URL = os.environ.get("EVENT_SERVICE_URL", "http://localhost:8001")
COGNITO_USER_POOL_ID = os.environ.get("COGNITO_USER_POOL_ID", "")
COGNITO_CLIENT_ID = os.environ.get("COGNITO_CLIENT_ID", "")

BOOKINGS_TABLE = os.environ.get("BOOKINGS_TABLE", "ticketing-bookings")
IDEMPOTENCY_TABLE = os.environ.get("IDEMPOTENCY_TABLE", "ticketing-idempotency")
REVIEWS_TABLE = os.environ.get("REVIEWS_TABLE", "ticketing-reviews")

MEMBER_DISCOUNT = "0.15"
CANCEL_HOURS_BEFORE = 24
