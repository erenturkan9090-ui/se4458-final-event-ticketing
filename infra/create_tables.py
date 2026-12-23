"""Creates the DynamoDB tables (on-demand billing).

Usage:  python infra/create_tables.py

ticketing-bookings       owned by booking-service
ticketing-idempotency    owned by booking-service (items expire after 24 h)
ticketing-reviews        owned by booking-service
ticketing-notifications  owned by notification-service (the reminder Lambda also writes here)
"""
import boto3

REGION = "eu-north-1"
ddb = boto3.client("dynamodb", region_name=REGION)


def s(name):
    return {"AttributeName": name, "AttributeType": "S"}


TABLES = [
    {
        "TableName": "ticketing-bookings",
        "AttributeDefinitions": [s("booking_id"), s("user_id"), s("event_id"), s("created_at"),
                                 s("event_date"), s("starts_at")],
        "KeySchema": [{"AttributeName": "booking_id", "KeyType": "HASH"}],
        "GlobalSecondaryIndexes": [
            # "my bookings", newest first
            {"IndexName": "by_user", "KeySchema": [{"AttributeName": "user_id", "KeyType": "HASH"},
                                                   {"AttributeName": "created_at", "KeyType": "RANGE"}],
             "Projection": {"ProjectionType": "ALL"}},
            # organizer: bookings of one event
            {"IndexName": "by_event", "KeySchema": [{"AttributeName": "event_id", "KeyType": "HASH"},
                                                    {"AttributeName": "created_at", "KeyType": "RANGE"}],
             "Projection": {"ProjectionType": "ALL"}},
            # reminder Lambda: bookings whose event is on a given day
            {"IndexName": "by_event_date", "KeySchema": [{"AttributeName": "event_date", "KeyType": "HASH"},
                                                         {"AttributeName": "starts_at", "KeyType": "RANGE"}],
             "Projection": {"ProjectionType": "ALL"}},
        ],
    },
    {
        "TableName": "ticketing-idempotency",
        "AttributeDefinitions": [s("key")],
        "KeySchema": [{"AttributeName": "key", "KeyType": "HASH"}],
        "ttl": "expires_at",
    },
    {
        "TableName": "ticketing-reviews",
        "AttributeDefinitions": [s("event_id"), s("user_id"), s("created_at")],
        # one review per user per event is enforced by the key itself
        "KeySchema": [{"AttributeName": "event_id", "KeyType": "HASH"},
                      {"AttributeName": "user_id", "KeyType": "RANGE"}],
        "GlobalSecondaryIndexes": [
            {"IndexName": "by_date", "KeySchema": [{"AttributeName": "event_id", "KeyType": "HASH"},
                                                   {"AttributeName": "created_at", "KeyType": "RANGE"}],
             "Projection": {"ProjectionType": "ALL"}},
        ],
    },
    {
        "TableName": "ticketing-notifications",
        "AttributeDefinitions": [s("user_id"), s("notification_id")],
        # notification_id is like "BookingCreated#BK-1A2B3C4D", so a duplicate message cannot add a second row
        "KeySchema": [{"AttributeName": "user_id", "KeyType": "HASH"},
                      {"AttributeName": "notification_id", "KeyType": "RANGE"}],
    },
]


def main():
    existing = ddb.list_tables()["TableNames"]
    for table in TABLES:
        ttl = table.pop("ttl", None)
        name = table["TableName"]
        if name in existing:
            print("exists:", name)
            continue
        ddb.create_table(BillingMode="PAY_PER_REQUEST", **table)
        ddb.get_waiter("table_exists").wait(TableName=name)
        if ttl:
            ddb.update_time_to_live(TableName=name, TimeToLiveSpecification={"Enabled": True, "AttributeName": ttl})
        print("created:", name)


if __name__ == "__main__":
    main()
