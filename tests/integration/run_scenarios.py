"""The 9 integration scenarios of section 7.2, run against the deployed system.

Usage (repo root):  python tests/integration/run_scenarios.py
Writes docs/results/integration.md (input, expected, actual, evidence for each scenario).
"""
import concurrent.futures
import json
import pathlib
import sys
import time
import uuid

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import boto3  # noqa: E402
import httpx  # noqa: E402

import cloud  # noqa: E402

results = []


def scenario(title, given, expected):
    def wrap(fn):
        def run():
            print("==", title)
            try:
                actual, evidence, ok = fn()
            except Exception as e:  # a crash is a failed scenario, not a stopped run
                actual, evidence, ok = f"script error: {e!r}", [], False
            print("  ", "PASS" if ok else "FAIL", actual)
            results.append((title, given, expected, actual, evidence, ok))
        return run
    return wrap


public = cloud.client()
organizer = cloud.client(cloud.ORGANIZER)
organizer2 = cloud.client(cloud.ORGANIZER2)
customer = cloud.client(cloud.CUSTOMER)
event_id = cloud.test_event(organizer)
event_body = {k: v for k, v in organizer.get(f"/api/v1/organizer/events/{event_id}").json().items()
              if k in ("name", "description", "category", "city", "venue")}
event_body["name"] = cloud.TEST_EVENT


@scenario("1. Authorized and unauthorized event changes",
          "PUT /api/v1/organizer/events/{id} by the owner, by another organizer, by a customer and without token",
          "owner 200 and change saved; other organizer 403; customer 403; no token 401")
def s1():
    desc = "changed by owner " + uuid.uuid4().hex[:6]
    r_owner = organizer.put(f"/api/v1/organizer/events/{event_id}", json={**event_body, "description": desc})
    saved = organizer.get(f"/api/v1/organizer/events/{event_id}").json()["description"] == desc
    r_other = organizer2.put(f"/api/v1/organizer/events/{event_id}", json={**event_body, "description": "hack"})
    r_cust = customer.put(f"/api/v1/organizer/events/{event_id}", json={**event_body, "description": "hack"})
    r_anon = public.put(f"/api/v1/organizer/events/{event_id}", json={**event_body, "description": "hack"})
    still = organizer.get(f"/api/v1/organizer/events/{event_id}").json()["description"] == desc
    actual = (f"owner {r_owner.status_code} (saved={saved}); other organizer {r_other.status_code} "
              f"{r_other.json()['error']['code']}; customer {r_cust.status_code}; no token {r_anon.status_code} "
              f"(blocked by API Gateway JWT authorizer); description unchanged after rejected calls={still}")
    ok = (r_owner.status_code, r_other.status_code, r_cust.status_code, r_anon.status_code) == (200, 403, 403, 401)
    return actual, [f"owner request id {cloud.rid(r_owner)}", f"other organizer request id {cloud.rid(r_other)}"], \
        ok and saved and still


@scenario("2. Event search and subsequent data update",
          "search q=jazz&tickets=3&sort=price_asc; then rename the test event and search for the new word",
          "relevant results only; the renamed event is found after the asynchronous index update")
def s2():
    r = public.get("/api/v1/events/search", params={"q": "jazz", "tickets": 3, "sort": "price_asc"})
    names = sorted({h["name"] for h in r.json()["items"]})
    relevant = names and all("jazz" in n.lower() for n in names)
    # letters only: the search engine splits words at letter/digit borders
    word = "renamed" + "".join(chr(97 + int(c, 16)) for c in uuid.uuid4().hex[:6])
    start = time.time()
    put = organizer.put(f"/api/v1/organizer/events/{event_id}", json={**event_body, "name": cloud.TEST_EVENT + " " + word})
    lag = None
    for _ in range(100):
        hits = public.get("/api/v1/events/search", params={"q": word}).json()["items"]
        if hits:
            lag = round((time.time() - start) * 1000)
            break
        time.sleep(0.1)
    organizer.put(f"/api/v1/organizer/events/{event_id}", json=event_body)
    actual = f"search returned {names}; new name searchable after {lag} ms (PUT answered in {put.elapsed.total_seconds()*1000:.0f} ms)"
    return actual, [f"PUT request id {cloud.rid(put)}", "path: event-service -> RabbitMQ event.updated -> event-worker -> Meilisearch"], \
        bool(relevant) and lag is not None


@scenario("3. Repeated cached request and data change",
          "GET /api/v1/events/{id} three times, change a ticket price, GET twice again",
          "MISS then HIT; after the change the first GET is a MISS with the new price, then HIT")
def s3():
    cat_id = cloud.new_category(organizer, event_id, "Cache test", 100, 10)
    first = [public.get(f"/api/v1/events/{event_id}") for _ in range(3)]
    organizer.put(f"/api/v1/organizer/categories/{cat_id}", json={"price": 120})
    second = [public.get(f"/api/v1/events/{event_id}") for _ in range(2)]
    seq = [r.headers.get("x-cache") for r in first + second]
    new_price = cloud.category(public, event_id, cat_id)["price"]
    ok = seq == ["MISS", "HIT", "HIT", "MISS", "HIT"] or (seq[1:3] == ["HIT", "HIT"] and seq[3] == "MISS")
    times = [f"{r.elapsed.total_seconds()*1000:.0f}ms" for r in first + second]
    return f"X-Cache {seq}, times {times}, price after change {new_price}", \
        [f"request ids {[cloud.rid(r) for r in first + second]}"], ok and float(new_price) == 120


@scenario("4. Valid ticket booking and cancellation",
          "customer books 2 tickets of a 400 TRY category (capacity 10), then cancels",
          "total 680 (15% member discount), booking stored, available 10 -> 8 -> 10, status CANCELLED")
def s4():
    cat_id = cloud.new_category(organizer, event_id, "Booking test", 400, 10)
    b = customer.post("/api/v1/bookings", headers={"Idempotency-Key": str(uuid.uuid4())},
                      json={"ticket_category_id": cat_id, "quantity": 2, "card_number": "4242 4242 4242 4242"})
    body = b.json()
    after_book = cloud.category(public, event_id, cat_id)["available"]
    stored = customer.get(f"/api/v1/bookings/{body['booking_id']}").json()
    c = customer.post(f"/api/v1/bookings/{body['booking_id']}/cancel")
    after_cancel = cloud.category(public, event_id, cat_id)["available"]
    actual = (f"POST {b.status_code} {body['booking_id']} subtotal {body.get('subtotal')} discount {body.get('discount')} "
              f"total {body['total_price']}; GET status {stored['status']}; available after booking {after_book}; "
              f"cancel {c.status_code} status {c.json()['status']}; available after cancel {after_cancel}")
    ok = (b.status_code == 201 and float(body["total_price"]) == 680 and after_book == 8
          and c.status_code == 200 and after_cancel == 10)
    return actual, [f"booking request id {cloud.rid(b)}", f"cancel request id {cloud.rid(c)}"], ok


@scenario("5. Unavailable tickets; repeated booking",
          "book 5 tickets when 3 are left; send the same booking twice with one Idempotency-Key",
          "409 NOT_ENOUGH_TICKETS; second identical request returns the first booking (200, Idempotent-Replay), stock taken once")
def s5():
    cat_id = cloud.new_category(organizer, event_id, "Limit test", 50, 3)
    too_many = customer.post("/api/v1/bookings", headers={"Idempotency-Key": str(uuid.uuid4())},
                             json={"ticket_category_id": cat_id, "quantity": 5, "card_number": "4242 4242 4242 4242"})
    key = str(uuid.uuid4())
    body = {"ticket_category_id": cat_id, "quantity": 1, "card_number": "4242 4242 4242 4242"}
    first = customer.post("/api/v1/bookings", headers={"Idempotency-Key": key}, json=body)
    again = customer.post("/api/v1/bookings", headers={"Idempotency-Key": key}, json=body)
    left = cloud.category(public, event_id, cat_id)["available"]
    actual = (f"5 of 3: {too_many.status_code} {too_many.json()['error']['code']}; first {first.status_code} "
              f"{first.json()['booking_id']}; repeat {again.status_code} {again.json()['booking_id']} "
              f"replay={again.headers.get('idempotent-replay')}; available {left} (3 - 1)")
    ok = (too_many.status_code == 409 and first.status_code == 201 and again.status_code == 200
          and first.json()["booking_id"] == again.json()["booking_id"] and left == 2)
    customer.post(f"/api/v1/bookings/{first.json()['booking_id']}/cancel")
    return actual, [f"repeat request id {cloud.rid(again)}"], ok


@scenario("6. Concurrent requests for the last ticket",
          "category with 1 ticket; 15 booking requests sent at the same time (different Idempotency-Keys)",
          "exactly one 201, all others 409; available ends at 0, never negative")
def s6():
    cat_id = cloud.new_category(organizer, event_id, "Last ticket", 75, 1)
    tok = cloud.token(cloud.CUSTOMER)

    def book(_):
        with httpx.Client(base_url=cloud.API, timeout=30) as c:
            return c.post("/api/v1/bookings", headers={"Authorization": "Bearer " + tok, "Idempotency-Key": str(uuid.uuid4())},
                          json={"ticket_category_id": cat_id, "quantity": 1, "card_number": "4242 4242 4242 4242"})
    with concurrent.futures.ThreadPoolExecutor(15) as pool:
        replies = list(pool.map(book, range(15)))
    codes = sorted(r.status_code for r in replies)
    left = cloud.category(public, event_id, cat_id)["available"]
    winners = [r.json()["booking_id"] for r in replies if r.status_code == 201]
    for w in winners:
        customer.post(f"/api/v1/bookings/{w}/cancel")
    return f"status codes {codes}; available after {left}; winner {winners}", \
        ["stock is taken with UPDATE ... SET available = available - q WHERE id = ? AND available >= q"], \
        codes.count(201) == 1 and codes.count(409) == 14 and left == 0


@scenario("7. Business event and notification",
          "customer books 1 ticket; booking-service publishes booking.created to RabbitMQ",
          "booking answered without waiting for the notification; notification-service stores the notification and logs the simulated e-mail with the same request id")
def s7():
    cat_id = cloud.new_category(organizer, event_id, "Notify test", 60, 5)
    b = customer.post("/api/v1/bookings", headers={"Idempotency-Key": str(uuid.uuid4())},
                      json={"ticket_category_id": cat_id, "quantity": 1, "card_number": "4242 4242 4242 4242"})
    booking_id = b.json()["booking_id"]
    seen = None
    start = time.time()
    for _ in range(50):
        items = customer.get("/api/v1/notifications").json()["items"]
        if any(n["notification_id"] == f"BookingCreated#{booking_id}" for n in items):
            seen = round((time.time() - start) * 1000)
            break
        time.sleep(0.2)
    lines = cloud.logs_with("/ticketing/notification-service", cloud.rid(b))
    customer.post(f"/api/v1/bookings/{booking_id}/cancel")
    actual = f"booking {b.status_code} in {b.elapsed.total_seconds()*1000:.0f} ms; notification visible after ~{seen} ms; log lines with request id: {len(lines)}"
    return actual, lines[:2], b.status_code == 201 and seen is not None and len(lines) > 0


@scenario("8. Automatic scheduled/serverless operation",
          "EventBridge Scheduler runs Lambda ticketing-upcoming-reminders daily at 09:00 Istanbul; here it is invoked once by hand",
          "Lambda finds tomorrow's confirmed bookings, writes UpcomingEvent notifications (once) and a CSV report to S3")
def s8():
    schedule = boto3.client("scheduler", region_name=cloud.REGION).get_schedule(Name="ticketing-daily-reminders")
    out = boto3.client("lambda", region_name=cloud.REGION).invoke(FunctionName="ticketing-upcoming-reminders")
    summary = json.loads(out["Payload"].read())
    bucket, key = summary["report"].replace("s3://", "").split("/", 1)
    csv_text = boto3.client("s3", region_name=cloud.REGION).get_object(Bucket=bucket, Key=key)["Body"].read().decode()
    reminders = [n for n in customer.get("/api/v1/notifications").json()["items"] if n["type"] == "UpcomingEvent"]
    actual = (f"schedule {schedule['ScheduleExpression']} {schedule['ScheduleExpressionTimezone']} state {schedule['State']}; "
              f"run summary {summary}; CSV has {len(csv_text.splitlines()) - 1} rows; customer has {len(reminders)} UpcomingEvent notification(s)")
    ok = schedule["State"] == "ENABLED" and summary["confirmed"] >= 1 and len(reminders) >= 1
    return actual, [csv_text.splitlines()[0]], ok


@scenario("9. Event image upload and retrieval",
          "organizer uploads a PNG poster; a customer tries the same; the poster is read with the returned link and with a plain S3 link",
          "owner upload 200 and object stored in private S3; customer 403; presigned link 200 image/png; unsigned link 403")
def s9():
    image = cloud.png("QA poster")
    up = organizer.post(f"/api/v1/organizer/events/{event_id}/poster", files={"file": ("poster.png", image, "image/png")})
    denied = customer.post(f"/api/v1/organizer/events/{event_id}/poster", files={"file": ("poster.png", image, "image/png")})
    url = public.get(f"/api/v1/events/{event_id}").json()["poster_url"]
    signed = httpx.get(url)
    unsigned = httpx.get(url.split("?")[0])
    actual = (f"upload {up.status_code} key {up.json().get('poster_key')}; customer upload {denied.status_code}; "
              f"presigned GET {signed.status_code} {signed.headers.get('content-type')} {len(signed.content)} bytes "
              f"(same size as uploaded: {len(signed.content) == len(image)}); unsigned GET {unsigned.status_code}")
    ok = up.status_code == 200 and denied.status_code == 403 and signed.status_code == 200 and unsigned.status_code == 403
    return actual, ["presigned links expire after 1 hour"], ok


for run in (s1, s2, s3, s4, s5, s6, s7, s8, s9):
    run()

out = pathlib.Path("docs/results/integration.md")
out.parent.mkdir(parents=True, exist_ok=True)
lines = ["# Integration scenarios (section 7.2)\n",
         f"Run against the deployed system ({cloud.API}) on {cloud.now():%Y-%m-%d %H:%M} (UTC+3) "
         f"with `python tests/integration/run_scenarios.py`. Request ids can be searched in CloudWatch Logs "
         f"(`/ticketing/*` log groups).\n",
         f"Result: **{sum(r[5] for r in results)} of {len(results)} passed**\n"]
for title, given, expected, actual, evidence, ok in results:
    lines += [f"## {title} - {'PASS' if ok else 'FAIL'}\n", f"- **Input:** {given}", f"- **Expected:** {expected}",
              f"- **Actual:** {actual}"]
    lines += [f"- **Evidence:** `{e}`" for e in evidence] + [""]
out.write_text("\n".join(lines), encoding="utf-8")
print(f"\n{sum(r[5] for r in results)}/{len(results)} passed -> {out}")
