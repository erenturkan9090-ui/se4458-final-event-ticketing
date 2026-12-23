# SE 4458 Final Project - Event Ticketing System (SahneBilet)

An event ticketing system built as microservices on AWS. Organizers create events with several dates and ticket
categories, customers search events, see details and reviews, book tickets with a member discount and cancel them.
Notifications, search indexing and rating updates run asynchronously over RabbitMQ, and a scheduled Lambda sends
reminders for tomorrow's events every morning.

Video (about 12 min, narrated in Turkish): https://drive.google.com/file/d/1nOkUJ7ggoZfhrRPhbHxq31usr5Ht3q2E/view?usp=sharing

## Deployed system

| What | URL |
|---|---|
| Frontend (CloudFront, HTTPS) | https://dbw0fnkhdbmv5.cloudfront.net |
| API Gateway (single entry point for all APIs) | https://c29a1f6vee.execute-api.eu-north-1.amazonaws.com |
| Swagger: event-service (`/api/v1`) | https://c29a1f6vee.execute-api.eu-north-1.amazonaws.com/docs/events/docs |
| Swagger: booking-service (`/api/v1`) | https://c29a1f6vee.execute-api.eu-north-1.amazonaws.com/docs/bookings/docs |
| Swagger: notification-service (`/api/v1`) | https://c29a1f6vee.execute-api.eu-north-1.amazonaws.com/docs/notifications/docs |
| Live architecture evidence page | https://dbw0fnkhdbmv5.cloudfront.net/evidence.html |

Demo accounts (one customer, two organizers) are given in the submission form, not in this repository.
To try protected endpoints in Swagger: log in on the frontend, run `sessionStorage.idToken` in the browser console,
copy the value and paste it into Swagger's "Authorize" dialog (without the word "Bearer").

## Technology choices

| Part | Choice | Why |
|---|---|---|
| Services | Python 3.13, FastAPI | small code, automatic OpenAPI / Swagger, pydantic validation |
| Gateway | Amazon API Gateway HTTP API + nginx on the VM | managed public entry with JWT check and throttling; nginx routes to the containers and rejects calls that do not come from API Gateway |
| Auth | Amazon Cognito user pool, group `organizers` | required; ID token is checked by API Gateway and again by the services |
| Relational DB | PostgreSQL 17 (event-service) | event -> dates -> ticket categories hierarchy, atomic stock updates, CHECK constraints |
| NoSQL DB | Amazon DynamoDB (booking and notification services) | write-once booking records with a few known access patterns; conditional writes for idempotency |
| Cache | Redis 7 | cache-aside for event details (the most called endpoint) |
| Messaging | RabbitMQ 4 | topic exchange, retries, dead-letter queues |
| Search | Meilisearch 1.12 | typo-tolerant text search with filters (date, city, price, rating, available tickets) |
| Serverless + schedule | AWS Lambda + EventBridge Scheduler | daily reminder job |
| Object storage | Amazon S3 (private, presigned links) | event posters, reminder CSV reports, the frontend |
| Frontend | plain HTML + JavaScript on S3 + CloudFront | no build step; talks to Cognito and API Gateway directly |
| Hosting | one EC2 t3.small with Docker Compose | low cost; every service is still its own container and image |
| Logs | CloudWatch Logs (`/ticketing/*`) | one place to follow a request id through all services |

## Services and responsibilities

| Service | Owns | Main endpoints |
|---|---|---|
| event-service | events, dates, ticket categories, stock (PostgreSQL), posters (S3), search index, event cache | `GET /api/v1/events/search`, `GET /api/v1/events/{id}`, `/api/v1/organizer/...` (create/update events, dates, categories, poster), internal stock API |
| event-worker | (same code as event-service) | consumes `event.updated`, `inventory.changed`, `review.submitted`: updates Meilisearch and event ratings |
| booking-service | bookings, reviews, idempotency keys (DynamoDB) | `POST/GET /api/v1/bookings`, `POST /api/v1/bookings/{id}/cancel`, `GET /api/v1/bookings/organizer/events/{id}`, `GET/POST /api/v1/reviews` |
| notification-service | notifications (DynamoDB) | consumes `booking.created` / `booking.cancelled`, `GET /api/v1/notifications` |
| reminder Lambda | - | every day at 09:00 (Europe/Istanbul): reminders for tomorrow's bookings + CSV report in S3 |

The three UI use cases: **event administration** (organizer: `organizer.html`, `organizer-event.html`),
**search and details** (`index.html`, `event.html`), **booking** (`event.html`, `bookings.html`).
Mockups: [UC1](docs/mockups/uc1-event-admin.png), [UC2](docs/mockups/uc2-search-details.png), [UC3](docs/mockups/uc3-booking.png).

Architecture diagram, deployment diagram and data models: **[docs/architecture.md](docs/architecture.md)**.

## Business assumptions and design decisions

| Topic | Assumption / decision | How it is implemented | Limitation |
|---|---|---|---|
| Event dates | One event can have several dates (occurrences); each date has its own ticket categories and stock | tables `occurrences`, `ticket_categories` | categories are not shared between dates |
| Availability | Stock is per ticket category, not per seat (no seat map) | `available` column, conditional UPDATE | no seat selection |
| Sales period | Tickets can be bought only between `sales_start` and `sales_end`, and sales must end before the event | `rules.check_sales_open`, CHECK constraint | - |
| Member discount | Every logged-in customer is a "member" and gets 15% off; anonymous users see the normal price and must log in to book | `MEMBER_DISCOUNT=0.15`, price is calculated by booking-service, not taken from the client | no loyalty levels |
| Price changes | The price is copied into the booking at booking time; later changes do not touch old bookings | `unit_price`, `total_price` in the booking item | - |
| Payment | Simulated: card numbers ending in `0002` are declined; then the reserved tickets are released again (compensation) | `rules.simulate_payment`, `event_client.release` | no real payment provider |
| Cancellation | Free cancellation until 24 h before the event; tickets go back on sale | `rules.check_can_cancel` | no refunds model |
| Reviews | Only customers with a CONFIRMED booking for the event can review it, once per event (attending is not checked) | DynamoDB key (event_id, user_id), transaction with a `#STATS` item | a customer could review before the event happens |
| Organizer ownership | An organizer can see and change only their own events and their bookings (customer e-mails masked) | `organizer_id` = Cognito `sub`, `check_owner` | no admin role |
| Double booking | The client sends an `Idempotency-Key`; the same key returns the first booking | DynamoDB conditional put, 24 h TTL | the key is per user |
| Search / cache sync | Changes are published as events; the search index is eventually consistent (about 0.2 s measured); the cache entry is deleted on every change | `event.updated`, `inventory.changed`, `cache.delete` | if a publish fails the index waits until the worker restarts (full reindex) |
| Time zone | Event dates are stored with time zone; "tomorrow" for reminders means Turkey time (UTC+3) | `event_date` field, Lambda | - |

## Deployment and configuration

Requirements: Python 3.13, Docker, an AWS account (`aws login`), region eu-north-1.

```
python -m venv .venv && .venv/Scripts/pip install -r requirements-dev.txt "botocore[crt]"
python infra/create_cognito.py      # user pool, app client, group, demo users (passwords -> demo-accounts.local.txt, git-ignored)
python infra/create_bucket.py       # private S3 bucket for posters and reports
python infra/create_tables.py       # 4 DynamoDB tables
python infra/create_lambda.py       # reminder Lambda + daily EventBridge schedule
python infra/create_ec2.py          # secrets in SSM, instance role, security group, EC2 + Elastic IP; user data starts docker compose
python infra/create_api_gateway.py https://<cloudfront-domain>   # HTTP API, JWT authorizer, routes, CORS, throttling, access log
python infra/deploy_frontend.py     # S3 + CloudFront, writes config.js with the API URL
python infra/seed.py                # demo events and bookings through the public API
python infra/deploy.py              # later code changes: git pull + docker compose up --build on EC2 through SSM
```

`python infra/show.py` shows what happens inside the deployed system without SSH: ticket stock in PostgreSQL
(`stock "Hamlet"`), RabbitMQ queues (`queues`), all log lines of one request (`trace <request id>`), container status
(`ps`) and `stop` / `start` of a container for failure tests.

Configuration lives in `.env` (template: `.env.example`). In the cloud the real values are generated by `create_ec2.py`
and stored in SSM Parameter Store (`/ticketing/env`); nothing secret is in git. `CACHE_ENABLED=false` turns the Redis
cache off (used in Experiment B).

Local run: `cp .env.example .env`, fill it, `docker compose up -d --build`, then `curl localhost/health`.
API calls need the `X-Gateway-Secret` header locally (API Gateway adds it in the cloud).
Note: the local stack uses the same DynamoDB tables as the cloud.

## Testing

| Test | Command | Result |
|---|---|---|
| Unit tests (21, business rules) | `python -m pytest tests/unit` | 21 passed |
| Integration scenarios 7.2 (deployed system) | `python tests/integration/run_scenarios.py` | 9 of 9 passed, [docs/results/integration.md](docs/results/integration.md) |
| Failure simulations 7.3 | `python tests/failure/run_failures.py` | 4 scenarios, [docs/results/failures.md](docs/results/failures.md) |
| Performance 7.4 (k6) | `python tests/k6/run_experiments.py` | [docs/results/performance.md](docs/results/performance.md) |

Unit tests cover pricing and discount rounding, date and sales-window validation, capacity changes below sold tickets,
ownership, payment decline, the 24 h cancellation rule, double cancellation, review eligibility, Turkey-time event dates,
e-mail masking and booking id uniqueness (successful and unsuccessful cases).

Integration results in short: unauthorized event changes get 403/401 and leave the data unchanged; a renamed event is
searchable about 0.2 s after the update; event details go MISS -> HIT -> MISS after a price change; booking 2 x 400 TRY
costs 680 TRY and moves stock 10 -> 8 -> 10 with cancel; 5 of 3 tickets gives 409 and a repeated Idempotency-Key returns
the same booking; **15 parallel requests for the last ticket give exactly one 201 and 14 x 409**; the booking
notification is stored about 0.1 s later with the same request id in the notification-service log; the Lambda writes
reminders once and a CSV report; poster upload works for the owner only and the S3 object is reachable only with the
presigned link.

### Failure simulation findings

| Failure | Observed | Recovery |
|---|---|---|
| Redis stopped | event details still 200 from PostgreSQL (X-Cache MISS), bookings still work, warning in the log | start Redis; cache refills on the next reads |
| notification-service stopped | bookings 201; 3 messages waited in the durable queue; all 3 notifications stored right after restart | start the service |
| Meilisearch stopped | search answers a controlled 503 `SEARCH_UNAVAILABLE`; details, booking and organizer updates keep working; the sync message ends in the DLQ | start Meilisearch, restart event-worker (full reindex) |
| Duplicate `booking.created` delivered twice more | one notification, two "duplicate ... skipped" log lines | nothing needed |

The Redis test found a real bug: Redis saved its memory to disk on stop and loaded it again on start, so an entry that
could not be invalidated during the outage came back as a HIT with old data. Redis now runs as a pure cache
(`--save "" --appendonly no`) and the re-run shows the correct data after the restart.

### Performance and caching analysis

See [docs/results/performance.md](docs/results/performance.md) for the full tables (concurrent users, requests,
duration, average and p95 latency, throughput, error rates) and the raw k6 files in `tests/k6/results/`.

- **Experiment A (10 / 50 / 100 users, 30 s each):** search scales almost linearly (9 -> 44 -> 88 req/s, p95 138 -> 179 ms,
  0 errors). Booking stops at about **32 bookings/s** at 50 users; with 100 users requests only wait longer (p95 2.8 s),
  still 0 errors and the stock matched the 2 321 successful bookings exactly. Bottleneck: one Python process per service on a
  shared burstable 2-vCPU VM and about 6 sequential network calls per booking.
- **Experiment B (30 users, 60 s, cache off vs on):** database queries 6 120 -> 42 (99.3% fewer, 21 cold misses), server
  time per request 4.4 -> 1.1 ms; client latency only 88.9 -> 85.2 ms because the network path from Turkey to Stockholm
  dominates. Redis mainly protects PostgreSQL from read load.

## Cost estimate

Details, sources (AWS Price List API, read 2026-12-23) and assumptions: **[docs/cost.md](docs/cost.md)**.

- **Scenario A (this deployment):** about 22.6 USD/month list price, 21.4 USD after always-free allowances, paid from
  the 140 USD AWS credit (0 USD cash). 97% of it is the EC2 instance, its public IP and disk; all containers share this one VM.
- **Scenario B (production workload, 2 AZ):** about 522 USD/month. Biggest items: Fargate services (159), Amazon MQ (106),
  Cognito for 20 000 active users (55), RDS Multi-AZ (52).

## Architecture and scalability questions

**1. Microservices: how were the boundaries chosen, and why PostgreSQL for one service and DynamoDB for another?**
The boundaries follow who owns which data and how often it changes together. Everything about an event (dates,
categories, stock, poster, search document) is changed by the organizer and read by everyone, so it is one service:
event-service. A booking is a different life cycle (create, cancel, review) and is owned by the customer, so it is
booking-service. Notifications are a side effect that must not block a booking, so they are a separate consumer service.
event-service needs a relational database: the data is a strict hierarchy with foreign keys, and the stock must be
changed atomically with a condition (`available >= q`), which PostgreSQL does in one statement. Bookings, reviews and
notifications are written once and then read by a few fixed patterns (by id, by user, by event, by date), which fit
DynamoDB keys and indexes directly. DynamoDB also gives conditional writes for idempotency and needs no connection pool,
so booking-service can scale out without exhausting database connections.

**2. Scalability: what if searches and bookings increase 100 times?**
100x of the given workload is about 130 req/s on average and maybe 2 000-3 000 req/s at peak. In this deployment the
first bottleneck is the single t3.small (CPU credits, 2 GB RAM shared by 9 containers), then the API Gateway stage
limit (100 req/s, set on purpose). The services are stateless (JWT auth, no session), so they can run as several
Fargate tasks behind a load balancer. Reads scale best: event details are served from Redis (Experiment B), and the
public search/detail GETs could also be cached for a few seconds in CloudFront. Meilisearch can get more memory or
replicas, since the index can always be rebuilt from PostgreSQL. PostgreSQL is the hardest part: reads can go to read
replicas, and the hot write path (stock update) is one short row update per booking, so even 100x bookings
(about 2 per second on average) is fine; a very popular event concentrates writes on one row, which is the real limit
(row lock contention) - it could be solved by splitting stock into several rows or a queue per event. DynamoDB
on-demand and Lambda scale automatically. RabbitMQ moves to a managed cluster, and consumers scale by adding instances
on the same queue.

**3. Consistency: how are overselling, duplicate bookings and inconsistent cache/search handled?**
Overselling: the stock is taken with `UPDATE ... SET available = available - q WHERE id = ? AND available >= q`;
if no row is updated the answer is 409. A CHECK constraint (`available >= 0`) protects it as well. Tested with 15 parallel
requests for the last ticket (one success) and with 20 buyers for 5 tickets locally. Duplicate bookings: the client
sends an `Idempotency-Key`; booking-service stores it with a conditional put, so a retry or double click returns the
first booking (`Idempotent-Replay: true`). The stock call uses the booking id as `booking_ref`, so a repeated reserve or
release does not change the stock twice. Booking and stock live in two databases, so there is no distributed
transaction: booking-service reserves first, then takes the payment, and releases the stock if the payment fails
(compensation) - visible in the logs. Duplicate messages: consumers are idempotent (`processed_messages` table in
event-service, conditional writes keyed by type + booking id in notification-service). Cache: every change deletes the
cache entry, and entries expire after 5 minutes anyway. Search: updated asynchronously (about 0.2 s), so a few hundred
milliseconds of stale results are accepted; the booking itself always checks the real stock, so stale search data can
never cause overselling.

**4. Communication and reliability: what is synchronous, what is asynchronous, and what if something is down?**
Synchronous: all user requests, and booking-service -> event-service for reserving and releasing stock (the customer
must know immediately). Asynchronous over RabbitMQ: search index updates, stock numbers in the index, rating updates
after reviews, booking notifications; scheduled: reminders. If a consumer is down, messages stay in the durable queue
and are processed after restart (failure simulation 2). If a consumer fails while processing, the message is retried
3 times and then goes to a dead-letter queue, from where it can be replayed (shovel). If Meilisearch is down, search
returns 503 but booking works (simulation 3). If Redis is down, reads fall back to PostgreSQL (simulation 1). If
event-service is down, booking-service answers 503 `EVENT_SERVICE_UNAVAILABLE` and no booking is stored, because the
stock cannot be checked. Every request has one id (API Gateway request id) that appears in the logs of every service.

**5. Deployment and cost: limitations of the demo and what high availability would need**
Everything except the managed AWS services runs on one EC2 instance in one Availability Zone: if the instance or its
disk fails, the APIs are down and PostgreSQL / RabbitMQ data could be lost (no backups). The instance is small, so load
tests are limited, and deploys restart containers (short downtime). For high availability: services on ECS Fargate in two
AZs behind an internal ALB, RDS PostgreSQL Multi-AZ with backups, ElastiCache with a replica, Amazon MQ (or SNS/SQS),
Meilisearch on its own instance, private subnets with a NAT gateway. This raises the monthly cost from about 22 USD to
about 522 USD (Scenario B), mostly for running everything twice and for managed services.

## Issues encountered

- nginx answered 403 on `/health`: an `if` at server level runs before location matching; the secret check was moved into each API location.
- event-service and event-worker created the schema at the same time and failed; fixed with a PostgreSQL advisory lock.
- Presigned S3 links returned 400 until the regional S3 endpoint and SigV4 were used.
- The first nginx docs route exposed the whole service, including `/internal` and `/metrics`; the docs routes were limited to `docs` and `openapi.json`.
- The request id was overwritten by nginx; now an incoming `X-Request-Id` is kept and forwarded to all services and messages.
- On EC2: Amazon Linux had no Docker buildx; the long gateway secret needed a bigger nginx `map_hash_bucket_size`.
- API Gateway `ANY` routes with a JWT authorizer also blocked the browser's CORS preflight (OPTIONS); routes are now per method.
- Redis restored stale cache entries after a restart (see failure simulations); fixed by disabling persistence.
- Meilisearch splits words at letter/digit borders, so the test words for search sync must be letters only.

## Known limitations

- Shared code (auth, errors, metrics) is copied into each service instead of a shared library.
- One instance role is used by all containers on the VM (in production each service would have its own task role).
- No outbox: if publishing a message fails twice, it is only logged; the search index is repaired by the full reindex at worker start.
- Reviews need a confirmed booking, not proof of attendance.
- `/metrics` is only reachable inside the VM.
- The automated tests use the demo customer account, so its booking list also shows (mostly cancelled) test bookings on the "QA Test Event".
- The local Docker setup and the cloud use the same DynamoDB tables.

## Repository layout

| Folder | Content |
|---|---|
| `services/event-service` | event-service and event-worker (FastAPI, PostgreSQL schema in `app/schema.sql`) |
| `services/booking-service` | booking-service (DynamoDB) |
| `services/notification-service` | notification-service (RabbitMQ consumer, DynamoDB) |
| `lambdas/reminder` | scheduled Lambda |
| `gateway` | nginx config template |
| `frontend` | HTML + JavaScript UI |
| `infra` | scripts that create and deploy all AWS resources, seed data |
| `tests` | unit, integration, failure and k6 performance tests |
| `docs` | architecture, data models, cost, mockups, test results |
