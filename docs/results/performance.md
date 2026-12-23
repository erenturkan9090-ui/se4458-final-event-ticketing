# Performance tests (section 7.4)

Run on 2026-12-23 16:48 (UTC+3) with `python tests/k6/run_experiments.py`.

**Environment:** k6 (grafana/k6 Docker image) on the student's PC in Izmir -> internet -> Amazon API Gateway HTTP API
(eu-north-1, stage throttling 100 req/s, burst 200) -> nginx -> services on one EC2 t3.small (2 vCPU burstable, 2 GB RAM).
The round trip from Turkey to Stockholm is part of every number below, so the absolute latencies are higher than the server time.

**Dataset:** 7 events with their dates and ticket categories (demo data from `infra/seed.py` plus the QA test event).
Write test: one ticket category with capacity 100 000, one ticket per booking, a new Idempotency-Key for every request,
simulated card that is always accepted. Every virtual user waits 1 s between requests (think time).
Raw k6 summaries: `tests/k6/results/*.json`.

## Experiment A - increasing load

| API | VUs | requests | duration | avg ms | p95 ms | req/s | failed | business 409 | gateway 429 | 5xx / network |
|---|---|---|---|---|---|---|---|---|---|---|
| search (read) | 10 | 279 | 30 s | 95 | 138 | 9.0 | 0.00% | 0 | 0 | 0 |
| search (read) | 50 | 1373 | 30 s | 103 | 154 | 44.2 | 0.00% | 0 | 0 | 0 |
| search (read) | 100 | 2736 | 30 s | 108 | 179 | 88.0 | 0.00% | 0 | 0 | 0 |
| booking (write) | 10 | 262 | 30 s | 154 | 288 | 8.5 | 0.00% | 0 | 0 | 0 |
| booking (write) | 50 | 1019 | 30 s | 496 | 755 | 32.5 | 0.00% | 0 | 0 | 0 |
| booking (write) | 100 | 1040 | 30 s | 1975 | 2818 | 32.2 | 0.00% | 0 | 0 | 0 |

Tickets left in the load-test category after the write runs: 97679 of 100000.

## Experiment B - Redis cache disabled vs enabled

Same endpoint (`GET /api/v1/events/{id}`), same 7 event ids picked at random, 30 VUs for 60 s,
0.5 s think time. Before each run event-service was restarted with `CACHE_ENABLED` changed and Redis was emptied,
so the "enabled" run starts cold: the first request for each event is a MISS, the rest are HITs.
DB queries and server time are read from event-service `/metrics` (internal only) before and after each run.

| cache | VUs | requests | duration | avg ms | p95 ms | req/s | failed | X-Cache HIT | X-Cache MISS (cold) | DISABLED | DB queries (event-service) | server time per request ms |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| disabled | 30 | 3060 | 60 s | 88.9 | 99.8 | 50.5 | 0.00% | 0 | 0 | 3060 | 6120 | 4.41 |
| enabled | 30 | 3075 | 60 s | 85.2 | 93.8 | 50.8 | 0.00% | 3054 | 21 | 0 | 42 | 1.11 |

## Observations and conclusions

**Experiment A, read (search):** throughput grows almost linearly with the users (9 -> 44 -> 88 req/s) and p95 stays
under 180 ms, with no errors. Search is served by Meilisearch from memory and the event-service call is short, so the
single t3.small is not the limit at this level. At 100 users the request rate is close to the API Gateway stage limit
(100 req/s); a little more load would produce 429 answers from the gateway, not from the services (none were seen).

**Experiment A, write (booking):** throughput stops at about **32 bookings/s**: 50 and 100 users give the same rate,
and with 100 users the extra requests only wait (average 0.5 s -> 2.0 s, p95 2.8 s). There were no errors and no
business rejections; exactly 2 321 tickets were taken from the 100 000 stock for 2 321 successful bookings, so the
stock count stayed correct under load. Reasons for the ceiling:
- a booking does about 6 network calls one after the other (idempotency key put, event-service reserve with a
  PostgreSQL transaction, booking put, idempotency update, RabbitMQ publish with confirm);
- each service runs as **one uvicorn process** (one Python process, so at most about one CPU core) on a 2-vCPU
  burstable instance shared by 9 containers. EC2 CPU went up to about 73% (5-minute maximum) during the write runs and
  the CPU credit balance was close to 0, so the instance was also running on burst.
Distinct test data was used (a fresh Idempotency-Key per request, a large-capacity category), so every non-201 answer
would have been an infrastructure error; there were none. Improvements: more uvicorn workers / more containers of
booking-service, a bigger or non-burstable instance, and in production separate Fargate tasks per service.

**Experiment B, cache:** with the cache enabled, event-service made **42 database queries instead of 6 120** (99.3%
fewer; 21 cold misses for 7 events, because the run started with an empty cache and the first requests arrived in
parallel) and the server time per request fell from **4.4 ms to 1.1 ms**. The latency seen by k6 improved only a little
(avg 88.9 -> 85.2 ms, p95 99.8 -> 93.8 ms) and the throughput is the same, because almost all of the measured time is the
network path Izmir -> Stockholm -> API Gateway -> EC2 (about 80 ms), not the server work. So the real gain of Redis
here is the lower database load (it protects PostgreSQL when traffic grows), not a faster page for one user. The
trade-off is up to 5 minutes of stale data if an invalidation is lost (see failure simulation 1) and one more component
to run. With the small dataset (7 events) the database is fast anyway; with thousands of events and joins the
difference in server time would be bigger.
