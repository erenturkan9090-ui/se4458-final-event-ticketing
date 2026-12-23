"""Fills the deployed system with demo data through the public API (like a real user would).

Usage:  python infra/seed.py
Needs demo-accounts.local.txt (written by create_cognito.py, never committed).
Dates are relative to today (up to about 2.5 months ahead), so the data stays usable during evaluation.
Running it again skips events that already exist.
"""
from datetime import datetime, timedelta, timezone

import boto3
import httpx

REGION = "eu-north-1"
TR = timezone(timedelta(hours=3))

apigw = boto3.client("apigatewayv2", region_name=REGION)
ssm = boto3.client("ssm", region_name=REGION)
API = [a for a in apigw.get_apis()["Items"] if a["Name"] == "ticketing-api"][0]["ApiEndpoint"]
env = dict(line.split("=", 1) for line in
           ssm.get_parameter(Name="/ticketing/env", WithDecryption=True)["Parameter"]["Value"].split())

accounts = {}
for line in open("demo-accounts.local.txt"):
    parts = line.split()
    if len(parts) >= 2:
        accounts[parts[0]] = parts[1]


def login(email):
    cognito = boto3.client("cognito-idp", region_name=REGION)
    result = cognito.initiate_auth(ClientId=env["COGNITO_CLIENT_ID"], AuthFlow="USER_PASSWORD_AUTH",
                                   AuthParameters={"USERNAME": email, "PASSWORD": accounts[email]})
    token = result["AuthenticationResult"]["IdToken"]
    return httpx.Client(base_url=API, headers={"Authorization": "Bearer " + token}, timeout=20)


def at(days, hour, minute=0):
    day = datetime.now(TR).date() + timedelta(days=days)
    return datetime(day.year, day.month, day.day, hour, minute, tzinfo=TR)


# (organizer, event, [(days from today, hour)], [(category, price, capacity)])
EVENTS = [
    ("organizer@demo.example.com",
     {"name": "Ege Jazz Night", "category": "concert", "city": "Izmir", "venue": "Arena Hall",
      "description": "Modern jazz trio and guest singers. Doors open one hour before."},
     [(1, 20), (15, 20), (30, 20), (65, 20)], [("Standard", 450, 120), ("VIP", 1200, 30)]),
    ("organizer@demo.example.com",
     {"name": "Hamlet", "category": "theatre", "city": "Istanbul", "venue": "Kadikoy Stage",
      "description": "Shakespeare's classic in Turkish, 2 hours 40 minutes with one break."},
     [(6, 19, 30), (13, 19, 30), (37, 19, 30), (72, 19, 30)], [("Balcony", 300, 80), ("Stalls", 520, 140)]),
    ("organizer@demo.example.com",
     {"name": "Izmir Derby", "category": "sports", "city": "Izmir", "venue": "Gursel Aksel Stadium",
      "description": "Local football derby. Tickets are checked with ID at the gate."},
     [(9, 18), (46, 18)], [("Stand", 250, 400), ("Covered", 400, 200)]),
    ("organizer2@demo.example.com",
     {"name": "Anatolian Rock Festival", "category": "concert", "city": "Ankara", "venue": "CerModern",
      "description": "Five bands, one evening. Food trucks on site."},
     [(20, 17), (80, 17)], [("General", 650, 500), ("Backstage", 2400, 20)]),
    ("organizer2@demo.example.com",
     {"name": "Stand-up: Bir Gece", "category": "other", "city": "Istanbul", "venue": "BKM Mutfak",
      "description": "Stand-up comedy in Turkish. 18+."},
     [(4, 21), (31, 21), (59, 21)], [("Seat", 380, 60)]),
    ("organizer2@demo.example.com",
     {"name": "Basketball: Final Four Watch Party", "category": "sports", "city": "Ankara", "venue": "Ankara Arena",
      "description": "Big-screen viewing with live commentary."},
     [(27, 20), (52, 20)], [("Floor", 150, 300)]),
]


def seed_events():
    for organizer, event, dates, categories in EVENTS:
        client = login(organizer)
        mine = client.get("/api/v1/organizer/events").json()["items"]
        if any(e["name"] == event["name"] for e in mine):
            print("exists:", event["name"])
            continue
        created = client.post("/api/v1/organizer/events", json=event)
        created.raise_for_status()
        event_id = created.json()["id"]
        for date in dates:
            starts = at(*date)
            occ = client.post(f"/api/v1/organizer/events/{event_id}/occurrences", json={
                "starts_at": starts.isoformat(),
                "sales_start": (datetime.now(TR) - timedelta(hours=1)).isoformat(),
                "sales_end": (starts - timedelta(hours=2)).isoformat(),
            })
            occ.raise_for_status()
            for name, price, capacity in categories:
                client.post(f"/api/v1/organizer/occurrences/{occ.json()['id']}/categories",
                            json={"name": name, "price": price, "capacity": capacity}).raise_for_status()
        print("created:", event["name"])


COLORS = {"concert": (88, 40, 120), "theatre": (120, 30, 40), "sports": (20, 90, 60), "other": (40, 70, 120)}


def poster(name, city, color):
    """Simple generated poster (needs Pillow), so the demo pages have images."""
    import io
    from PIL import Image, ImageDraw
    image = Image.new("RGB", (600, 800), color)
    draw = ImageDraw.Draw(image)
    draw.rectangle([30, 30, 570, 770], outline=(255, 207, 92), width=6)
    draw.text((60, 330), name, fill=(255, 255, 255), font_size=44)
    draw.text((60, 400), city, fill=(255, 207, 92), font_size=32)
    buf = io.BytesIO()
    image.save(buf, "PNG")
    return buf.getvalue()


def seed_posters():
    for organizer, event, _, _ in EVENTS:
        client = login(organizer)
        for e in client.get("/api/v1/organizer/events").json()["items"]:
            if e["name"] != event["name"]:
                continue
            if client.get(f"/api/v1/organizer/events/{e['id']}").json().get("poster_url"):
                continue
            image = poster(event["name"], event["city"], COLORS[event["category"]])
            client.post(f"/api/v1/organizer/events/{e['id']}/poster",
                        files={"file": ("poster.png", image, "image/png")}).raise_for_status()
            print("poster:", event["name"])


def seed_bookings():
    customer = login("customer@demo.example.com")
    wanted = {"Ege Jazz Night": ("VIP", 2), "Hamlet": ("Stalls", 1)}
    booked = {b["event_name"] for b in customer.get("/api/v1/bookings").json()["items"]} & set(wanted)
    found = customer.get("/api/v1/events/search", params={"page_size": 50}).json()["items"]
    for hit in sorted(found, key=lambda h: h["starts_at_iso"]):
        if hit["name"] not in wanted or hit["name"] in booked:
            continue
        category_name, quantity = wanted[hit["name"]]
        event = customer.get(f"/api/v1/events/{hit['event_id']}").json()
        category = next(c for o in event["occurrences"] for c in o["ticket_categories"] if c["name"] == category_name)
        r = customer.post("/api/v1/bookings", headers={"Idempotency-Key": f"seed-{category['id']}"},
                          json={"ticket_category_id": category["id"], "quantity": quantity,
                                "card_number": "4242 4242 4242 4242"})
        r.raise_for_status()
        booked.add(hit["name"])
        print("booked:", r.json()["booking_id"], hit["name"], r.json()["total_price"])
        if hit["name"] == "Hamlet":
            customer.post("/api/v1/reviews", json={"event_id": hit["event_id"], "rating": 5,
                                                   "comment": "Great acting, the second half was excellent."})


if __name__ == "__main__":
    seed_events()
    seed_posters()
    seed_bookings()
