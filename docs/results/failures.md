# Failure simulations (section 7.3)

Run on the deployed EC2 stack on 2026-12-23 16:40 (UTC+3) with `python tests/failure/run_failures.py`. Components are stopped with docker compose through AWS SSM (no SSH) and started again at the end of each scenario.

## 1. Redis unavailable

- **Failure introduced:** `docker compose stop redis` on EC2
- **Expected behaviour:** event details still served from PostgreSQL (graceful degradation), bookings still work
- **Observed behaviour:**
  - before: X-Cache ['MISS', 'HIT'], [252, 78] ms
  - redis stopped: status [200, 200, 200], X-Cache ['MISS', 'MISS', 'MISS'], [273, 100, 98] ms (every request reads PostgreSQL)
  - booking while redis is down: 201 BK-9D2D0A9B (stock change works; cache delete fails and is only logged)
  - event-service log: `2026-12-23 13:37:13,518 WARNING cache redis get failed, using database: Error -2 connecting to redis:6379. Name or service not known.`
  - redis started again: X-Cache ['MISS', 'HIT', 'HIT'] (starts empty, cache rebuilt by the next reads)
  - first answer after restart contains the category created while Redis was down: True
- **Business impact:** none for correctness; slower reads and more database load while Redis is down
- **Recovery:** `docker compose start redis`; the cache fills again on the next reads (cache-aside), no manual step
- **Limitations:** an invalidation that fails while Redis is down is not retried. The first run of this test showed stale data: Redis saved its memory to disk on stop and loaded it on start, so the old entry came back as a HIT without the changes made during the outage. Fixed by running Redis as a pure cache (`--save "" --appendonly no`).

## 2. Message consumer stopped

- **Failure introduced:** `docker compose stop notification-service`
- **Expected behaviour:** bookings are not affected; messages wait in RabbitMQ and are processed after the consumer restarts
- **Observed behaviour:**
  - 3 bookings while notification-service is stopped: [201, 201, 201]
  - queue notification-service.bookings holds 3 message(s) (durable queue, persistent messages)
  - notifications for these bookings in DynamoDB before restart: 0 (GET /api/v1/notifications itself answers 502 while its service is down)
  - after restart: 3 of 3 notifications stored within 0 s; queue now 0
- **Business impact:** customers get their confirmation late; no booking or payment is lost
- **Recovery:** `docker compose start notification-service`; it consumes the backlog automatically
- **Limitations:** RabbitMQ runs in one container on the same EC2 instance; if the instance disk is lost, unprocessed messages are lost too

## 3. Search service unavailable

- **Failure introduced:** `docker compose stop meilisearch`
- **Expected behaviour:** search returns a controlled 503 error; the rest of the system keeps working; the index is repaired afterwards
- **Observed behaviour:**
  - search: 503 {'code': 'SEARCH_UNAVAILABLE', 'message': 'search is temporarily unavailable, please try again later'}
  - event details still work: 200
  - organizer update while search is down: 200 (saved in PostgreSQL)
  - after retries the event.updated message is in the dead-letter queue: 1 message(s)
  - after starting Meilisearch and restarting event-worker (full reindex at start): search finds the change = True
- **Business impact:** customers cannot search for a while, but event pages, booking and organizer changes still work
- **Recovery:** start Meilisearch, then restart event-worker: it rebuilds the whole index from PostgreSQL
- **Limitations:** the failed sync messages stay in the DLQ (they can be replayed with the shovel); there is no automatic reindex when Meilisearch comes back, it needs the worker restart

## 4. Duplicate business event delivered

- **Failure introduced:** the same `booking.created` message published two extra times to RabbitMQ
- **Expected behaviour:** the consumer is idempotent: one notification, duplicates are skipped and logged
- **Observed behaviour:**
  - booking BK-542AC2FE created normally, then the same booking.created message was published 2 more times: True
  - notifications stored for this booking: 1 (expected 1)
  - notification-service logged 2 skipped duplicate(s): `2026-12-23 13:40:15,089 INFO notification-service duplicate BookingCreated for BK-542AC2FE skipped req=duplicate-test`
- **Business impact:** none: the customer gets one confirmation
- **Recovery:** nothing to do; duplicates are acknowledged and dropped
- **Limitations:** duplicate detection depends on DynamoDB conditional writes keyed by type + booking id; event-service uses a processed_messages table for the same purpose

## State after the run

```
running on i-0d52f39a39424370b ...
Success
booking-service Up 24 minutes
event-service Up 24 minutes
event-worker Up 20 seconds
meilisearch Up 35 seconds
nginx Up 2 minutes
notification-service Up About a minute
postgres Up 24 minutes
rabbitmq Up 24 minutes
redis Up About a minute
```
