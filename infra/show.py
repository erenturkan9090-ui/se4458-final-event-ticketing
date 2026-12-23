"""Small helper to show what happens inside the deployed system (used in the demo video).

python infra/show.py stock "Hamlet"     ticket stock of an event, read from PostgreSQL on EC2
python infra/show.py queues             RabbitMQ queues with message and consumer counts
python infra/show.py trace <request id> all log lines of one request in every service (CloudWatch)
python infra/show.py stop redis         stop a container (redis, meilisearch, notification-service, ...)
python infra/show.py start redis        start it again
python infra/show.py ps                 container status
"""
import re
import subprocess
import sys
import time

import boto3

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
REGION = "eu-north-1"


def on_server(command):
    out = subprocess.run([sys.executable, "infra/deploy.py", command], capture_output=True, text=True, encoding="utf-8")
    print("\n".join(out.stdout.splitlines()[2:]))  # skip "running on ..." and the status line


def stock(event_name):
    name = event_name.replace("'", "''")
    sql = ("SELECT to_char(o.starts_at AT TIME ZONE 'Europe/Istanbul', 'YYYY-MM-DD HH24:MI') AS date, "
           "c.name AS category, c.price, c.capacity, c.available "
           "FROM ticket_categories c JOIN occurrences o ON o.id = c.occurrence_id JOIN events e ON e.id = o.event_id "
           f"WHERE e.name = '{name}' ORDER BY o.starts_at, c.name")
    # the SQL goes through stdin, so no shell quoting problems
    on_server(f"cat <<'SQL' | COMPOSE exec -T postgres sh -c 'psql -U \"$POSTGRES_USER\" -d \"$POSTGRES_DB\"'\n{sql};\nSQL")


def trace(request_id):
    logs = boto3.client("logs", region_name=REGION)
    lines = []
    for group in ["/ticketing/api-gateway", "/ticketing/nginx", "/ticketing/booking-service",
                  "/ticketing/event-service", "/ticketing/notification-service"]:
        events = logs.filter_log_events(logGroupName=group, startTime=int((time.time() - 24 * 3600) * 1000),
                                        filterPattern=f'"{request_id}"').get("events", [])
        # the client IP in the API Gateway access log is left out
        lines += [(e["timestamp"], group, re.sub(r'"ip": "[^"]*", ', "", e["message"].strip())) for e in events]
    for ts, group, message in sorted(lines):
        print(f"{time.strftime('%H:%M:%S', time.localtime(ts / 1000))}  {group:32} {message[:160]}")
    if not lines:
        print("no lines yet (logs arrive in CloudWatch after a few seconds)")


command = sys.argv[1] if len(sys.argv) > 1 else ""
if command == "stock" and len(sys.argv) > 2:
    stock(sys.argv[2])
elif command == "queues":
    on_server("COMPOSE exec -T rabbitmq rabbitmqctl list_queues -q name messages consumers")
elif command == "trace" and len(sys.argv) > 2:
    trace(sys.argv[2])
elif command in ("stop", "start") and len(sys.argv) > 2:
    on_server(f"COMPOSE {command} {sys.argv[2]} && COMPOSE ps --format '{{{{.Service}}}}: {{{{.Status}}}}'")
elif command == "ps":
    on_server("COMPOSE ps --format '{{.Service}}: {{.Status}}'")
else:
    print(__doc__)
