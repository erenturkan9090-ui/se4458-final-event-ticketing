"""Small helpers shared by the integration, failure and performance scripts (deployed system)."""
import io
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone

import boto3
import httpx

REGION = "eu-north-1"
TR = timezone(timedelta(hours=3))
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

_apigw = boto3.client("apigatewayv2", region_name=REGION)
API = [a for a in _apigw.get_apis()["Items"] if a["Name"] == "ticketing-api"][0]["ApiEndpoint"]
ENV = dict(line.split("=", 1) for line in boto3.client("ssm", region_name=REGION).get_parameter(
    Name="/ticketing/env", WithDecryption=True)["Parameter"]["Value"].split())

_accounts = {}
for _line in open("demo-accounts.local.txt"):
    _parts = _line.split()
    if len(_parts) >= 2:
        _accounts[_parts[0]] = _parts[1]

CUSTOMER = "customer@demo.example.com"
ORGANIZER = "organizer@demo.example.com"
ORGANIZER2 = "organizer2@demo.example.com"
TEST_EVENT = "QA Test Event (automated tests)"


def token(email):
    result = boto3.client("cognito-idp", region_name=REGION).initiate_auth(
        ClientId=ENV["COGNITO_CLIENT_ID"], AuthFlow="USER_PASSWORD_AUTH",
        AuthParameters={"USERNAME": email, "PASSWORD": _accounts[email]})
    return result["AuthenticationResult"]["IdToken"]


def client(email=None):
    headers = {"Authorization": "Bearer " + token(email)} if email else {}
    return httpx.Client(base_url=API, headers=headers, timeout=30)


def rid(response):
    """API Gateway request id: the same id is in every service log in CloudWatch."""
    return response.headers.get("apigw-requestid", "-")


def now():
    return datetime.now(TR)


def png(text, color=(45, 42, 74)):
    from PIL import Image, ImageDraw
    image = Image.new("RGB", (600, 800), color)
    draw = ImageDraw.Draw(image)
    draw.rectangle([30, 30, 570, 770], outline=(255, 207, 92), width=6)
    draw.text((60, 360), text, fill=(255, 255, 255), font_size=40)
    buf = io.BytesIO()
    image.save(buf, "PNG")
    return buf.getvalue()


def test_event(organizer):
    """Creates (once) a separate event for tests, so demo events are not changed."""
    mine = organizer.get("/api/v1/organizer/events").json()["items"]
    found = [e for e in mine if e["name"].startswith("QA Test Event")]
    if found:
        return found[0]["id"]
    event = organizer.post("/api/v1/organizer/events", json={
        "name": TEST_EVENT, "category": "other", "city": "Izmir", "venue": "Test Hall",
        "description": "Used by the automated integration and load tests."}).json()
    starts = (now() + timedelta(days=30)).replace(hour=20, minute=0, second=0, microsecond=0)
    organizer.post(f"/api/v1/organizer/events/{event['id']}/occurrences", json={
        "starts_at": starts.isoformat(), "sales_start": (now() - timedelta(hours=1)).isoformat(),
        "sales_end": (starts - timedelta(hours=2)).isoformat()}).raise_for_status()
    return event["id"]


def new_category(organizer, event_id, name, price, capacity):
    event = organizer.get(f"/api/v1/organizer/events/{event_id}").json()
    occ_id = event["occurrences"][0]["id"]
    name = f"{name} {now():%H%M%S}"  # names are unique per date, so every run gets new ones
    r = organizer.post(f"/api/v1/organizer/occurrences/{occ_id}/categories",
                       json={"name": name, "price": price, "capacity": capacity})
    r.raise_for_status()
    return r.json()["id"]


def category(public, event_id, category_id):
    event = public.get(f"/api/v1/events/{event_id}").json()
    return next(c for o in event["occurrences"] for c in o["ticket_categories"] if c["id"] == category_id)


def on_server(command, timeout=600):
    """Runs a shell command on EC2 (in /opt/ticketing) through infra/deploy.py; returns its output."""
    out = subprocess.run([sys.executable, "infra/deploy.py", command], capture_output=True, text=True,
                         encoding="utf-8", timeout=timeout)
    return out.stdout + out.stderr


def logs_with(group, text, minutes=15, wait=40):
    """CloudWatch lines containing text (logs arrive after a few seconds)."""
    logs = boto3.client("logs", region_name=REGION)
    deadline = time.time() + wait
    while True:
        events = logs.filter_log_events(logGroupName=group, startTime=int((time.time() - minutes * 60) * 1000),
                                        filterPattern=f'"{text}"').get("events", [])
        if events or time.time() > deadline:
            return [e["message"].strip() for e in events]
        time.sleep(5)
