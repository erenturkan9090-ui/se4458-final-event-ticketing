# SE 4458 Final - Event Ticketing System - Plan

Due: 10 January 2027. Region: eu-north-1. Agreed on 23 December 2026.

## Tech stack

- Backend: Python 3.13 + FastAPI (Swagger UI and OpenAPI come built in)
- Frontend: plain HTML + JavaScript, hosted on S3
- Relational DB: PostgreSQL (Docker on EC2)
- NoSQL DB: Amazon DynamoDB
- Cache: Redis, Broker: RabbitMQ, Search: Meilisearch (all Docker on EC2)
- Auth: Amazon Cognito (groups: `organizers`; a user with no group is a customer)
- Gateway: Amazon API Gateway HTTP API with a Cognito JWT authorizer, sending to nginx on EC2
- Serverless: AWS Lambda, run every day by EventBridge Scheduler
- Storage: S3 (event posters, daily reports)
- Logs: CloudWatch Logs (Docker awslogs driver + Lambda logs) and a simple `/metrics` endpoint
- Load tests: k6

## Services

| Service | Data | Responsibility |
|---|---|---|
| event-service | PostgreSQL | events, occurrences, ticket categories, prices, capacity; organizer ownership checks; poster upload to S3; Redis cache for event details; search through Meilisearch; inventory reserve/release (atomic SQL `available >= n`) |
| search-indexer (same code as event-service, worker process) | Meilisearch | consumes EventUpdated / TicketAvailabilityChanged and updates the index |
| booking-service | DynamoDB | bookings with a price snapshot, idempotency keys, cancellation, reviews (only customers with a booking for the event) |
| notification-service | DynamoDB (notifications table) | consumes BookingCreated / BookingCancelled, retries, dead-letter queue |
| reminder Lambda | DynamoDB + S3 | runs daily: reminders for events in the next 24 hours, daily sales report to S3 |

Business events: EventUpdated, TicketAvailabilityChanged, BookingCreated, BookingCancelled, ReviewSubmitted (event-service updates the average rating).

Booking flow: booking-service calls event-service `POST /internal/v1/inventory/reserve` inside the Docker network (not through the public gateway). The call uses the booking reference as an idempotency key (unique row in Postgres). If writing the booking to DynamoDB fails after the reserve, booking-service calls release. Customers get a 15% discount when logged in.

Gateway security: API Gateway adds a secret header and nginx rejects requests without it. Only port 80 (and SSH from my IP) is open on EC2. The services also check the JWT for roles and ownership.

## Cost (demo, monthly, eu-north-1)

- t3.small: 0.0216 $/h, about 15.8 $
- Public IPv4: about 3.7 $
- EBS gp3 20 GB: about 1.6 $
- DynamoDB, Lambda, Cognito, S3, Scheduler, CloudWatch: about 0 $ at this usage
- API Gateway HTTP API: about 1 $ per million requests
- Total: about 21 $/month, paid from the 140 $ Free plan credit (expires 2027-06-23)

## Milestones

| Dates | Work |
|---|---|
| 23-24 Dec | repo skeleton, docker-compose, Cognito pool, UI mockups |
| 25-28 Dec | event-service, cache, search sync, S3 upload |
| 29 Dec - 1 Jan | booking-service, notification-service, events |
| 2-3 Jan | frontend, Lambda + Scheduler, deploy to EC2 + API Gateway |
| 4-6 Jan | unit tests, integration scenarios, 3 failure simulations, k6 experiments A and B |
| 7-9 Jan | cost scenarios, diagrams, README (Q1-Q5), video |
| 10 Jan | spare day, submit |
