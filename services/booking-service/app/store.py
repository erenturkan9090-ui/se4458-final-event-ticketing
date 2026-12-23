"""DynamoDB access for bookings, idempotency keys and reviews."""
import base64
import json
import time

import boto3
from boto3.dynamodb.conditions import Attr, Key
from botocore.exceptions import ClientError

from . import config, metrics
from .errors import ApiError

ddb = boto3.resource("dynamodb", region_name=config.AWS_REGION)
bookings = ddb.Table(config.BOOKINGS_TABLE)
idempotency = ddb.Table(config.IDEMPOTENCY_TABLE)
reviews = ddb.Table(config.REVIEWS_TABLE)

STATS = "#STATS"  # one item per event in the reviews table that holds sum and count


def is_condition_failed(e):
    return e.response["Error"]["Code"] in ("ConditionalCheckFailedException", "TransactionCanceledException")


def encode_cursor(last_key):
    return base64.urlsafe_b64encode(json.dumps(last_key).encode()).decode() if last_key else None


def decode_cursor(cursor):
    if not cursor:
        return None
    try:
        return json.loads(base64.urlsafe_b64decode(cursor.encode()))
    except Exception:
        raise ApiError(400, "VALIDATION_ERROR", "cursor is not valid")


def _page(table, index, key_condition, limit, cursor, newest_first=True):
    metrics.inc("dynamodb_queries_total")
    args = {"IndexName": index, "KeyConditionExpression": key_condition, "Limit": limit,
            "ScanIndexForward": not newest_first}
    start = decode_cursor(cursor)
    if start:
        args["ExclusiveStartKey"] = start
    resp = table.query(**args)
    return {"items": resp["Items"], "next_cursor": encode_cursor(resp.get("LastEvaluatedKey"))}


# ---------- idempotency ----------

def claim_idempotency_key(key, booking_id):
    """Returns None if we got the key, or the existing item if the request was seen before."""
    try:
        idempotency.put_item(
            Item={"key": key, "booking_id": booking_id, "status": "IN_PROGRESS",
                  "expires_at": int(time.time()) + 24 * 3600},
            ConditionExpression="attribute_not_exists(#k)",
            ExpressionAttributeNames={"#k": "key"},
        )
        return None
    except ClientError as e:
        if not is_condition_failed(e):
            raise
    return idempotency.get_item(Key={"key": key}, ConsistentRead=True).get("Item")


def finish_idempotency_key(key):
    idempotency.update_item(Key={"key": key}, UpdateExpression="SET #s = :done",
                            ExpressionAttributeNames={"#s": "status"}, ExpressionAttributeValues={":done": "DONE"})


def drop_idempotency_key(key):
    """After a failed booking the customer must be able to try again with the same key."""
    idempotency.delete_item(Key={"key": key})


# ---------- bookings ----------

def put_booking(item):
    bookings.put_item(Item=item, ConditionExpression="attribute_not_exists(booking_id)")


def get_booking(booking_id):
    metrics.inc("dynamodb_queries_total")
    return bookings.get_item(Key={"booking_id": booking_id}, ConsistentRead=True).get("Item")


def mark_cancelled(booking_id, now_iso):
    """Conditional update: two cancel requests at once cannot both succeed."""
    try:
        resp = bookings.update_item(
            Key={"booking_id": booking_id},
            UpdateExpression="SET #s = :cancelled, cancelled_at = :now",
            ConditionExpression="#s = :confirmed",
            ExpressionAttributeNames={"#s": "status"},
            ExpressionAttributeValues={":cancelled": "CANCELLED", ":confirmed": "CONFIRMED", ":now": now_iso},
            ReturnValues="ALL_NEW",
        )
        return resp["Attributes"]
    except ClientError as e:
        if is_condition_failed(e):
            raise ApiError(409, "ALREADY_CANCELLED", "this booking is already cancelled")
        raise


def user_bookings(user_id, limit=20, cursor=None):
    return _page(bookings, "by_user", Key("user_id").eq(user_id), limit, cursor)


def event_bookings(event_id, limit=20, cursor=None):
    return _page(bookings, "by_event", Key("event_id").eq(event_id), limit, cursor)


def user_bookings_for_event(user_id, event_id):
    metrics.inc("dynamodb_queries_total")
    resp = bookings.query(IndexName="by_user", KeyConditionExpression=Key("user_id").eq(user_id),
                          FilterExpression=Attr("event_id").eq(event_id))
    return resp["Items"]


# ---------- reviews ----------

def add_review(item):
    """Saves the review and updates the event's sum/count in one transaction.
    The condition makes a second review by the same user fail."""
    client = ddb.meta.client  # this client converts plain Python values itself
    try:
        client.transact_write_items(TransactItems=[
            {"Put": {
                "TableName": config.REVIEWS_TABLE,
                "Item": item,
                "ConditionExpression": "attribute_not_exists(user_id)",
            }},
            {"Update": {
                "TableName": config.REVIEWS_TABLE,
                "Key": {"event_id": item["event_id"], "user_id": STATS},
                "UpdateExpression": "ADD rating_sum :r, rating_count :one",
                "ExpressionAttributeValues": {":r": item["rating"], ":one": 1},
            }},
        ])
    except ClientError as e:
        if is_condition_failed(e):
            raise ApiError(409, "ALREADY_REVIEWED", "you have already reviewed this event")
        raise
    stats = reviews.get_item(Key={"event_id": item["event_id"], "user_id": STATS}, ConsistentRead=True)["Item"]
    return int(stats["rating_sum"]), int(stats["rating_count"])


def event_reviews(event_id, limit=10, cursor=None):
    return _page(reviews, "by_date", Key("event_id").eq(event_id), limit, cursor)


def review_stats(event_id):
    item = reviews.get_item(Key={"event_id": event_id, "user_id": STATS}).get("Item")
    if not item:
        return 0, 0
    return int(item["rating_sum"]), int(item["rating_count"])
