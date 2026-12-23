# SE 4458 Final Project - Event Ticketing System

Work in progress. See [docs/PLAN.md](docs/PLAN.md) for the agreed plan and milestones.

## Layout

| Folder | Content |
|---|---|
| `services/event-service` | events, dates, ticket categories, inventory (PostgreSQL, Redis, Meilisearch) |
| `services/booking-service` | bookings and reviews (DynamoDB) |
| `services/notification-service` | RabbitMQ consumer for booking notifications |
| `lambdas/reminder` | daily scheduled Lambda (reminders + sales report) |
| `gateway` | nginx config behind Amazon API Gateway |
| `frontend` | plain HTML + JavaScript web UI |
| `infra` | scripts that create AWS resources (Cognito, ...) |
| `docs/mockups` | UI mockups for the three use cases |

## Run locally

```
cp .env.example .env      # then fill in the values
docker compose up -d --build
curl localhost/health
```

Requests to `/api/...` need the `X-Gateway-Secret` header (API Gateway adds it in the cloud).

## UI mockups

- [Use case 1 - Event administration](docs/mockups/uc1-event-admin.png)
- [Use case 2 - Search and details](docs/mockups/uc2-search-details.png)
- [Use case 3 - Ticket booking](docs/mockups/uc3-booking.png)
