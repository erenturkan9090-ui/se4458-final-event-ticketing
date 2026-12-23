# SE 4458 Final Project - Event Ticketing System

Work in progress. See [docs/PLAN.md](docs/PLAN.md) for the agreed plan and milestones.

## Deployed system

| What | URL |
|---|---|
| Frontend (CloudFront, HTTPS) | https://dbw0fnkhdbmv5.cloudfront.net |
| API Gateway (single entry point) | https://c29a1f6vee.execute-api.eu-north-1.amazonaws.com |
| Swagger: event-service | https://c29a1f6vee.execute-api.eu-north-1.amazonaws.com/docs/events/docs |
| Swagger: booking-service | https://c29a1f6vee.execute-api.eu-north-1.amazonaws.com/docs/bookings/docs |
| Swagger: notification-service | https://c29a1f6vee.execute-api.eu-north-1.amazonaws.com/docs/notifications/docs |

Demo accounts (customer and organizer) are given in the submission form, not in this repository.

Deploy scripts (all in `infra/`, run in this order the first time): `create_cognito.py`, `create_bucket.py`,
`create_tables.py`, `create_lambda.py`, `create_ec2.py`, `create_api_gateway.py <frontend url>`,
`deploy_frontend.py`, `seed.py`. Later code changes: `deploy.py` (git pull + rebuild on EC2 via SSM).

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
