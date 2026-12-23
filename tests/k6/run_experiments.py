"""Runs k6 Experiments A and B against the deployed system and writes docs/results/performance.md.

Usage (repo root, Docker running):  python tests/k6/run_experiments.py
k6 runs in the grafana/k6 Docker image on the student's PC; the target is API Gateway in eu-north-1.
Raw k6 summaries are saved in tests/k6/results/.
"""
import json
import pathlib
import re
import subprocess
import sys
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
import cloud  # noqa: E402

HERE = pathlib.Path(__file__).resolve().parent
RESULTS = HERE / "results"
RESULTS.mkdir(exist_ok=True)


def k6(script, name, **env):
    args = ["docker", "run", "--rm", "-v", f"{HERE}:/scripts", "grafana/k6:latest", "run", "--quiet",
            "--summary-export", f"/scripts/results/{name}.json", "-e", f"API={cloud.API}"]
    for key, value in env.items():
        args += ["-e", f"{key}={value}"]
    print("k6", name, flush=True)
    subprocess.run(args + [f"/scripts/{script}"], check=False, capture_output=True)
    return json.loads((RESULTS / f"{name}.json").read_text())


def row(name, vus, summary, extra=""):
    m = summary["metrics"]
    d = m["http_req_duration"]
    count = m["http_reqs"]["count"]
    failed = m.get("http_req_failed", {}).get("value", 0)
    infra = m.get("infra_errors", {}).get("count", 0)
    throttled = m.get("throttled_429", {}).get("count", 0)
    business = m.get("business_rejections", {}).get("count", 0)
    return (f"| {name} | {vus} | {count} | 30 s | {d['avg']:.0f} | {d['p(95)']:.0f} | {m['http_reqs']['rate']:.1f} | "
            f"{failed * 100:.2f}% | {business} | {throttled} | {infra} |{extra}")


def metrics():
    out = cloud.on_server("COMPOSE exec -T event-service python -c \"import urllib.request;"
                          "print(urllib.request.urlopen('http://localhost:8000/metrics').read().decode())\"")
    return {k: float(v) for k, v in re.findall(r"^(\w+) ([\d.]+)$", out, re.M)}


def set_cache(enabled):
    cloud.on_server(f"sed -i 's/^CACHE_ENABLED=.*/CACHE_ENABLED={'true' if enabled else 'false'}/' .env && "
                    "COMPOSE up -d event-service && sleep 8 && COMPOSE exec -T redis redis-cli FLUSHALL")


public = cloud.client()
organizer = cloud.client(cloud.ORGANIZER)
event_id = cloud.test_event(organizer)
category_id = cloud.new_category(organizer, event_id, "Load test", 10, 100000)
token = cloud.token(cloud.CUSTOMER)
event_ids = sorted({h["event_id"] for h in public.get("/api/v1/events/search", params={"page_size": 50}).json()["items"]})

# ---------- Experiment A ----------
table_a = []
for vus in (10, 50, 100):
    table_a.append(row("search (read)", vus, k6("experiment_a_read.js", f"a_read_{vus}", VUS=vus)))
    time.sleep(5)
for vus in (10, 50, 100):
    table_a.append(row("booking (write)", vus, k6("experiment_a_write.js", f"a_write_{vus}", VUS=vus,
                                                    TOKEN=token, CATEGORY=category_id)))
    time.sleep(5)
left = cloud.category(public, event_id, category_id)["available"]

# ---------- Experiment B ----------
B_VUS = 30
table_b = []
for enabled in (False, True):
    set_cache(enabled)
    before = metrics()
    s = k6("experiment_b_cache.js", f"b_cache_{'on' if enabled else 'off'}", VUS=B_VUS, DURATION="60s",
           EVENT_IDS=",".join(event_ids))
    after = metrics()
    m = s["metrics"]
    d = m["http_req_duration"]
    db = after.get("db_queries_total", 0) - before.get("db_queries_total", 0)
    server_ms = ((after.get("event_details_seconds_sum", 0) - before.get("event_details_seconds_sum", 0)) * 1000
                 / max(1, m["http_reqs"]["count"]))
    table_b.append(
        f"| {'enabled' if enabled else 'disabled'} | {B_VUS} | {m['http_reqs']['count']} | 60 s | {d['avg']:.1f} | "
        f"{d['p(95)']:.1f} | {m['http_reqs']['rate']:.1f} | {m.get('http_req_failed', {}).get('value', 0) * 100:.2f}% | "
        f"{m.get('cache_hit', {}).get('count', 0)} | {m.get('cache_miss', {}).get('count', 0)} | "
        f"{m.get('cache_disabled', {}).get('count', 0)} | {db:.0f} | {server_ms:.2f} |")
set_cache(True)

head_a = ("| API | VUs | requests | duration | avg ms | p95 ms | req/s | failed | business 409 | gateway 429 | 5xx / network |\n"
          "|---|---|---|---|---|---|---|---|---|---|---|")
head_b = ("| cache | VUs | requests | duration | avg ms | p95 ms | req/s | failed | X-Cache HIT | X-Cache MISS (cold) | "
          "DISABLED | DB queries (event-service) | server time per request ms |\n|---|---|---|---|---|---|---|---|---|---|---|---|---|")
text = f"""# Performance tests (section 7.4)

Run on {cloud.now():%Y-%m-%d %H:%M} (UTC+3) with `python tests/k6/run_experiments.py`.

**Environment:** k6 (grafana/k6 Docker image) on the student's PC in Izmir -> internet -> Amazon API Gateway HTTP API
(eu-north-1, stage throttling 100 req/s, burst 200) -> nginx -> services on one EC2 t3.small (2 vCPU burstable, 2 GB RAM).
The round trip from Turkey to Stockholm is part of every number below, so the absolute latencies are higher than the server time.

**Dataset:** {len(event_ids)} events with their dates and ticket categories (demo data from `infra/seed.py` plus the QA test event).
Write test: one ticket category with capacity 100 000, one ticket per booking, a new Idempotency-Key for every request,
simulated card that is always accepted. Every virtual user waits 1 s between requests (think time).
Raw k6 summaries: `tests/k6/results/*.json`.

## Experiment A - increasing load

{head_a}
{chr(10).join(table_a)}

Tickets left in the load-test category after the write runs: {left} of 100000.

## Experiment B - Redis cache disabled vs enabled

Same endpoint (`GET /api/v1/events/{{id}}`), same {len(event_ids)} event ids picked at random, {B_VUS} VUs for 60 s,
0.5 s think time. Before each run event-service was restarted with `CACHE_ENABLED` changed and Redis was emptied,
so the "enabled" run starts cold: the first request for each event is a MISS, the rest are HITs.
DB queries and server time are read from event-service `/metrics` (internal only) before and after each run.

{head_b}
{chr(10).join(table_b)}
"""
out = pathlib.Path("docs/results/performance.md")
out.write_text(text, encoding="utf-8")
print(text)
