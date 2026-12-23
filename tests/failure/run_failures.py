"""Failure simulations (section 7.3) on the deployed system. Each one breaks a component on EC2
(through SSM), checks the behaviour through API Gateway and restores the system at the end.

Usage (repo root):  python tests/failure/run_failures.py
Writes docs/results/failures.md
"""
import base64
import pathlib
import re
import sys
import time
import uuid

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import cloud  # noqa: E402

public = cloud.client()
organizer = cloud.client(cloud.ORGANIZER)
customer = cloud.client(cloud.CUSTOMER)
event_id = cloud.test_event(organizer)
report = []


def queues():
    out = cloud.on_server("COMPOSE exec -T rabbitmq rabbitmqctl list_queues -q name messages")
    return dict(re.findall(r"^(\S+)\s+(\d+)\s*$", out, re.M))


def notifications_in_dynamodb(booking_ids):
    import boto3
    table = boto3.resource("dynamodb", region_name=cloud.REGION).Table("ticketing-notifications")
    items = table.scan()["Items"]
    return sum(1 for n in items for i in booking_ids if n["notification_id"] == f"BookingCreated#{i}")


def book(cat_id):
    return customer.post("/api/v1/bookings", headers={"Idempotency-Key": str(uuid.uuid4())},
                         json={"ticket_category_id": cat_id, "quantity": 1, "card_number": "4242 4242 4242 4242"})


def section(title, introduced, expected, observed, impact, recovery, limitation):
    print("==", title)
    for line in observed:
        print("  ", line)
    report.append(f"## {title}\n\n- **Failure introduced:** {introduced}\n- **Expected behaviour:** {expected}\n"
                  "- **Observed behaviour:**\n" + "\n".join(f"  - {o}" for o in observed) +
                  f"\n- **Business impact:** {impact}\n- **Recovery:** {recovery}\n- **Limitations:** {limitation}\n")


# ---------- 1. Redis unavailable ----------
def redis_down():
    obs = []
    warm = [public.get(f"/api/v1/events/{event_id}") for _ in range(2)]
    obs.append(f"before: X-Cache {[r.headers.get('x-cache') for r in warm]}, "
               f"{[round(r.elapsed.total_seconds()*1000) for r in warm]} ms")
    cloud.on_server("COMPOSE stop redis")
    down = [public.get(f"/api/v1/events/{event_id}") for _ in range(3)]
    obs.append(f"redis stopped: status {[r.status_code for r in down]}, X-Cache {[r.headers.get('x-cache') for r in down]}, "
               f"{[round(r.elapsed.total_seconds()*1000) for r in down]} ms (every request reads PostgreSQL)")
    cat_id = cloud.new_category(organizer, event_id, "Redis down", 80, 5)
    b = book(cat_id)
    obs.append(f"booking while redis is down: {b.status_code} {b.json().get('booking_id')} "
               "(stock change works; cache delete fails and is only logged)")
    lines = cloud.logs_with("/ticketing/event-service", "redis get failed", minutes=5)
    obs.append(f"event-service log: `{lines[-1][:160] if lines else 'no line found'}`")
    cloud.on_server("COMPOSE start redis")
    time.sleep(3)
    back = [public.get(f"/api/v1/events/{event_id}") for _ in range(3)]
    obs.append(f"redis started again: X-Cache {[r.headers.get('x-cache') for r in back]} (starts empty, cache rebuilt by the next reads)")
    has_new = any(c["name"].startswith("Redis down") for o in back[0].json()["occurrences"] for c in o["ticket_categories"])
    obs.append(f"first answer after restart contains the category created while Redis was down: {has_new}")
    customer.post(f"/api/v1/bookings/{b.json()['booking_id']}/cancel")
    section("1. Redis unavailable", "`docker compose stop redis` on EC2",
            "event details still served from PostgreSQL (graceful degradation), bookings still work",
            obs, "none for correctness; slower reads and more database load while Redis is down",
            "`docker compose start redis`; the cache fills again on the next reads (cache-aside), no manual step",
            "an invalidation that fails while Redis is down is not retried. The first run of this test showed stale data: "
            "Redis saved its memory to disk on stop and loaded it on start, so the old entry came back as a HIT without the "
            "changes made during the outage. Fixed by running Redis as a pure cache (`--save \"\" --appendonly no`).")


# ---------- 2. Message consumer stopped ----------
def consumer_stopped():
    obs = []
    cloud.on_server("COMPOSE stop notification-service")
    cat_id = cloud.new_category(organizer, event_id, "Consumer down", 70, 5)
    bookings = [book(cat_id) for _ in range(3)]
    obs.append(f"3 bookings while notification-service is stopped: {[b.status_code for b in bookings]}")
    q = queues()
    obs.append(f"queue notification-service.bookings holds {q.get('notification-service.bookings')} message(s) (durable queue, persistent messages)")
    ids = [b.json()["booking_id"] for b in bookings]
    stored = notifications_in_dynamodb(ids)
    obs.append(f"notifications for these bookings in DynamoDB before restart: {stored} "
               "(GET /api/v1/notifications itself answers 502 while its service is down)")
    cloud.on_server("COMPOSE start notification-service")
    start = time.time()
    for _ in range(30):
        have = {n["notification_id"] for n in customer.get("/api/v1/notifications").json()["items"]}
        if all(f"BookingCreated#{i}" in have for i in ids):
            break
        time.sleep(1)
    obs.append(f"after restart: {sum(f'BookingCreated#{i}' in have for i in ids)} of 3 notifications stored "
               f"within {time.time() - start:.0f} s; queue now {queues().get('notification-service.bookings')}")
    for i in ids:
        customer.post(f"/api/v1/bookings/{i}/cancel")
    section("2. Message consumer stopped", "`docker compose stop notification-service`",
            "bookings are not affected; messages wait in RabbitMQ and are processed after the consumer restarts",
            obs, "customers get their confirmation late; no booking or payment is lost",
            "`docker compose start notification-service`; it consumes the backlog automatically",
            "RabbitMQ runs in one container on the same EC2 instance; if the instance disk is lost, unprocessed messages are lost too")


# ---------- 3. Search service unavailable ----------
def search_down():
    obs = []
    cloud.on_server("COMPOSE stop meilisearch")
    s = public.get("/api/v1/events/search", params={"q": "jazz"})
    obs.append(f"search: {s.status_code} {s.json().get('error')}")
    d = public.get(f"/api/v1/events/{event_id}")
    obs.append(f"event details still work: {d.status_code}")
    body = {k: v for k, v in organizer.get(f"/api/v1/organizer/events/{event_id}").json().items()
            if k in ("name", "description", "category", "city", "venue")}
    word = "offline" + "".join(chr(97 + int(c, 16)) for c in uuid.uuid4().hex[:6])
    u = organizer.put(f"/api/v1/organizer/events/{event_id}", json={**body, "description": word})
    obs.append(f"organizer update while search is down: {u.status_code} (saved in PostgreSQL)")
    time.sleep(15)
    obs.append(f"after retries the event.updated message is in the dead-letter queue: {queues().get('event-service.search-sync.dlq')} message(s)")
    cloud.on_server("COMPOSE start meilisearch && sleep 5 && COMPOSE restart event-worker")
    found = False
    for _ in range(30):
        r = public.get("/api/v1/events/search", params={"q": word})
        if r.status_code == 200 and r.json()["items"]:
            found = True
            break
        time.sleep(2)
    obs.append(f"after starting Meilisearch and restarting event-worker (full reindex at start): search finds the change = {found}")
    section("3. Search service unavailable", "`docker compose stop meilisearch`",
            "search returns a controlled 503 error; the rest of the system keeps working; the index is repaired afterwards",
            obs, "customers cannot search for a while, but event pages, booking and organizer changes still work",
            "start Meilisearch, then restart event-worker: it rebuilds the whole index from PostgreSQL",
            "the failed sync messages stay in the DLQ (they can be replayed with the shovel); there is no automatic reindex "
            "when Meilisearch comes back, it needs the worker restart")


# ---------- 4. Duplicate business event delivered ----------
def duplicate_event():
    obs = []
    cat_id = cloud.new_category(organizer, event_id, "Duplicate", 90, 5)
    b = book(cat_id)
    booking_id = b.json()["booking_id"]
    time.sleep(3)
    script = f"""
import json, os, pika
from app import store
from app.routes_bookings import booking_event
item = store.get_booking("{booking_id}")
body = json.dumps({{"message_id": "dup-{booking_id}", "type": "BookingCreated", "occurred_at": item["created_at"],
                   "correlation_id": "duplicate-test", "data": booking_event(item)}}, default=str)
conn = pika.BlockingConnection(pika.URLParameters(os.environ["RABBITMQ_URL"]))
ch = conn.channel()
for _ in range(2):
    ch.basic_publish("ticketing", "booking.created", body, pika.BasicProperties(delivery_mode=2, message_id="dup-{booking_id}"))
conn.close()
print("published twice")
"""
    encoded = base64.b64encode(script.encode()).decode()
    out = cloud.on_server(f"echo {encoded} | base64 -d | COMPOSE exec -T booking-service python -")
    obs.append(f"booking {booking_id} created normally, then the same booking.created message was published 2 more times: "
               f"{'published twice' in out}")
    time.sleep(3)
    items = [n for n in customer.get("/api/v1/notifications").json()["items"]
             if n["notification_id"].endswith(booking_id) and n["type"] == "BookingCreated"]
    obs.append(f"notifications stored for this booking: {len(items)} (expected 1)")
    lines = cloud.logs_with("/ticketing/notification-service", f"duplicate BookingCreated for {booking_id}", minutes=5)
    obs.append(f"notification-service logged {len(lines)} skipped duplicate(s): `{lines[0][:140] if lines else '-'}`")
    customer.post(f"/api/v1/bookings/{booking_id}/cancel")
    section("4. Duplicate business event delivered", "the same `booking.created` message published two extra times to RabbitMQ",
            "the consumer is idempotent: one notification, duplicates are skipped and logged",
            obs, "none: the customer gets one confirmation",
            "nothing to do; duplicates are acknowledged and dropped",
            "duplicate detection depends on DynamoDB conditional writes keyed by type + booking id; "
            "event-service uses a processed_messages table for the same purpose")


for step in (redis_down, consumer_stopped, search_down, duplicate_event):
    step()

final = cloud.on_server("COMPOSE ps --format '{{.Service}} {{.Status}}'")
out = pathlib.Path("docs/results/failures.md")
out.parent.mkdir(parents=True, exist_ok=True)
out.write_text("# Failure simulations (section 7.3)\n\n"
               f"Run on the deployed EC2 stack on {cloud.now():%Y-%m-%d %H:%M} (UTC+3) with "
               "`python tests/failure/run_failures.py`. Components are stopped with docker compose through AWS SSM "
               "(no SSH) and started again at the end of each scenario.\n\n" + "\n".join(report) +
               "\n## State after the run\n\n```\n" + final.strip() + "\n```\n", encoding="utf-8")
print("->", out)
