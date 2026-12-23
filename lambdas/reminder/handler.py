"""Daily reminder Lambda (EventBridge Scheduler, every day 09:00 Europe/Istanbul).

Rules:
- finds CONFIRMED bookings whose event is TOMORROW (Turkey date)
- writes one "UpcomingEvent" notification per booking into the notifications table;
  the key is "UpcomingEvent#<booking id>", so running twice never sends two reminders
- writes an attendance report (CSV, one row per event date and ticket category)
  to s3://<bucket>/reports/upcoming/<date>.csv for the organizers

It reads DynamoDB directly (bookings table, by_event_date index), so it does not
need to reach the EC2 instance.
"""
import csv
import io
import json
import logging
import os
from datetime import datetime, timedelta, timezone

import boto3
from boto3.dynamodb.conditions import Key
from botocore.exceptions import ClientError

log = logging.getLogger()
log.setLevel(logging.INFO)

TURKEY = timezone(timedelta(hours=3))

ddb = boto3.resource("dynamodb")
bookings = ddb.Table(os.environ["BOOKINGS_TABLE"])
notifications = ddb.Table(os.environ["NOTIFICATIONS_TABLE"])
s3 = boto3.client("s3")
BUCKET = os.environ["REPORT_BUCKET"]


def bookings_on(day):
    items = []
    args = {"IndexName": "by_event_date", "KeyConditionExpression": Key("event_date").eq(day)}
    while True:
        resp = bookings.query(**args)
        items.extend(resp["Items"])
        if "LastEvaluatedKey" not in resp:
            return items
        args["ExclusiveStartKey"] = resp["LastEvaluatedKey"]


def send_reminder(b):
    """Returns True if a new reminder was stored, False if it was already there."""
    starts = datetime.fromisoformat(b["starts_at"]).astimezone(TURKEY).strftime("%d %b %Y %H:%M")
    try:
        notifications.put_item(
            Item={
                "user_id": b["user_id"],
                "notification_id": f"UpcomingEvent#{b['booking_id']}",
                "type": "UpcomingEvent",
                "booking_id": b["booking_id"],
                "channel": "email (simulated)",
                "to": b["user_email"],
                "text": f"Reminder: {b['event_name']} starts tomorrow at {starts}. "
                        f"Booking {b['booking_id']}, {b['quantity']} x {b['category_name']}.",
                "created_at": datetime.now(timezone.utc).isoformat(),
                "correlation_id": "scheduler",
            },
            ConditionExpression="attribute_not_exists(notification_id)",
        )
        return True
    except ClientError as e:
        if e.response["Error"]["Code"] == "ConditionalCheckFailedException":
            return False
        raise


def build_report(confirmed):
    rows = {}
    for b in confirmed:
        key = (b["event_name"], b["starts_at"], b["category_name"])
        row = rows.setdefault(key, {"bookings": 0, "tickets": 0, "revenue": 0.0})
        row["bookings"] += 1
        row["tickets"] += int(b["quantity"])
        row["revenue"] += float(b["total_price"])
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(["event", "starts_at", "category", "bookings", "tickets", "revenue_try"])
    for (event, starts_at, category), r in sorted(rows.items()):
        writer.writerow([event, starts_at, category, r["bookings"], r["tickets"], f"{r['revenue']:.2f}"])
    return out.getvalue()


def handler(event, context):
    tomorrow = (datetime.now(TURKEY) + timedelta(days=1)).strftime("%Y-%m-%d")
    all_bookings = bookings_on(tomorrow)
    confirmed = [b for b in all_bookings if b["status"] == "CONFIRMED"]

    sent = skipped = 0
    for b in confirmed:
        if send_reminder(b):
            sent += 1
        else:
            skipped += 1

    report_key = f"reports/upcoming/{tomorrow}.csv"
    s3.put_object(Bucket=BUCKET, Key=report_key, Body=build_report(confirmed).encode(), ContentType="text/csv")

    summary = {
        "date": tomorrow,
        "bookings_found": len(all_bookings),
        "confirmed": len(confirmed),
        "reminders_sent": sent,
        "already_sent": skipped,
        "report": f"s3://{BUCKET}/{report_key}",
    }
    log.info("reminder run %s", json.dumps(summary))
    return summary
