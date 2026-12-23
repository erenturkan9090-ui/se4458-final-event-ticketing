import os

AWS_REGION = os.environ.get("AWS_REGION", "eu-north-1")
RABBITMQ_URL = os.environ.get("RABBITMQ_URL", "amqp://guest:guest@localhost:5672/")
COGNITO_USER_POOL_ID = os.environ.get("COGNITO_USER_POOL_ID", "")
COGNITO_CLIENT_ID = os.environ.get("COGNITO_CLIENT_ID", "")
NOTIFICATIONS_TABLE = os.environ.get("NOTIFICATIONS_TABLE", "ticketing-notifications")

# failure simulation: pretend the e-mail provider is down
NOTIFICATION_FAIL = os.environ.get("NOTIFICATION_FAIL", "false").lower() == "true"
