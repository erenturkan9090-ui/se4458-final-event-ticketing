# Cloud cost calculation (section 8)

- **Region:** eu-north-1 (Stockholm). Prices are on-demand, USD, without tax.
- **Pricing sources:** AWS Price List API (`boto3` `pricing.get_products`, location "EU (Stockholm)"), read on **2026-12-23**;
  CloudFront from the AWS CloudFront pricing page (Europe). The calculation is in [`cost_calc.py`](cost_calc.py) and can be re-run.
- **1 month = 730 hours.**

## Scenario A - the deployed demonstration

All Docker containers (nginx, 3 services, worker, PostgreSQL, Redis, RabbitMQ, Meilisearch) share **one** EC2 instance,
so the VM is counted once. Usage is the expected evaluation period traffic (a few thousand requests a day, load tests included).

| Component | Configuration / usage | List price $/month | Free tier | After free tier |
|---|---|---|---|---|
| EC2 t3.small (all containers) | 1 instance x 730 h x 0.0216 | 15.77 | - | 15.77 |
| Public IPv4 (Elastic IP) | 730 h x 0.005 | 3.65 | - | 3.65 |
| EBS gp3 | 20 GB x 0.0836 | 1.67 | - | 1.67 |
| API Gateway HTTP API | 0.2 M requests x 1.06/M | 0.21 | - | 0.21 |
| DynamoDB on-demand (4 tables) | 50k WRU x 0.67/M + 200k RRU x 0.1345/M + 1 GB x 0.269 | 0.33 | 25 GB storage always free | 0.06 |
| Lambda (reminders) | 31 runs x 0.6 s x 128 MB | 0.00 | always free 1M requests, 400k GB-s | 0.00 |
| EventBridge Scheduler | 31 invocations | 0.00 | 14M invocations free | 0.00 |
| S3 (posters, reports, frontend) | 0.1 GB x 0.023 + 20k GET x 0.0004/1k | 0.01 | - | 0.01 |
| CloudFront | 2 GB x 0.085 + 50k HTTPS requests x 0.012/10k | 0.23 | always free 1 TB + 10M requests | 0.00 |
| Cognito (Lite tier) | < 50 MAU | 0.00 | first 10 000 MAU free | 0.00 |
| CloudWatch Logs | 1 GB ingested x 0.54 + 1 GB stored x 0.028 | 0.57 | 5 GB ingestion free | 0.00 |
| SSM Parameter Store (standard) | 1 parameter | 0.00 | standard parameters free | 0.00 |
| Data transfer out (API answers) | 2 GB x 0.09 | 0.18 | 100 GB / month free | 0.00 |
| **Total** | | **22.62** | | **21.37** |

**Discounts shown separately:**
- "Free tier" is the AWS always-free allowance (CloudFront 1 TB, Lambda 1M requests, 5 GB logs, 100 GB transfer out,
  25 GB DynamoDB storage, 10 000 Cognito MAU, 14M Scheduler invocations).
- The account is on the AWS Free plan with **140 USD credits** (valid until 2027-06-23). The about **21.4 USD/month** left
  after the free tier is paid from these credits, so the cash cost during the project is **0 USD**; the credit lasts about 6 months.
- Almost all of the cost is the always-on VM, its public IP and its disk (97%). Stopping the instance outside the
  evaluation period would cut it to about 5.3 USD/month (IP + disk), but the project must stay reachable, so it runs all the time.

## Scenario B - production workload

Monthly workload from the assignment: 100 000 registered / 20 000 active customers, 5 000 events, 1M searches,
2M event-detail requests, 50 000 bookings, 500 000 messages, 500 000 function invocations, 50 GB images, 20 GB database,
100 GB outbound transfer.

**Proposed architecture:** API Gateway HTTP API -> VPC link -> internal ALB -> ECS Fargate services in private subnets in
2 Availability Zones (2 tasks per service), RDS PostgreSQL Multi-AZ, ElastiCache Redis with a replica, Amazon MQ for
RabbitMQ, Meilisearch on its own EC2 instance (the index can always be rebuilt from PostgreSQL), DynamoDB, Lambda +
EventBridge Scheduler, S3 + CloudFront for posters and the frontend, Cognito, CloudWatch.

**Assumptions:**
- 3.5M API requests a month (1M search + 2M details + 50k bookings + 0.45M other calls). That is only about 1.3 req/s on
  average; a peak of 20x (about 30 req/s) is still small, so the sizes below are chosen for **availability**, not raw load.
- Each booking is about 6 DynamoDB write units (booking + 3 GSIs + idempotency key + update); notifications and reviews
  add the rest -> 0.5M WRU; reads 2M RRU.
- 80 GB of the 100 GB outbound goes through CloudFront (posters, static files), 20 GB are API answers.
- 30% of event-detail views load the poster from S3 (0.6M GET); 15 GB logs a month.
- Lambda: 0.5 s average, 128 MB. Free tier is not subtracted in this scenario (it would save about 10 USD).

| Component | Configuration / usage | $/month |
|---|---|---|
| API Gateway HTTP API | 3.50 M requests x 1.06/M | 3.71 |
| Application Load Balancer (internal, VPC link) | 730 h x 0.02394 + 1 LCU x 730 h x 0.0076 | 23.02 |
| ECS Fargate: 4 services x 2 tasks (2 AZ) | 8 tasks x (0.5 vCPU x 0.0445 + 1 GB x 0.0049) x 730 h | 158.56 |
| Meilisearch on EC2 t4g.medium + 20 GB gp3 | 730 h x 0.0344 + 20 x 0.0836 | 26.78 |
| RDS PostgreSQL db.t4g.small Multi-AZ | 730 h x 0.065 + 20 GB gp3 x 0.24 | 52.25 |
| ElastiCache Redis cache.t4g.micro primary + replica | 2 x 730 h x 0.02 | 29.20 |
| Amazon MQ RabbitMQ mq.m7g.medium single-instance | 730 h x 0.1454 | 106.14 |
| DynamoDB on-demand | 0.5 M WRU x 0.67 + 2 M RRU x 0.1345 + 3 GB x 0.269 (PITR not included) | 1.41 |
| Lambda | 0.5 M invocations x 0.20/M + 31 250 GB-s x 0.0000166667 | 0.62 |
| EventBridge Scheduler | daily schedules, < 14 M invocations | 0.00 |
| S3 posters | 50 GB x 0.023 + 0.6 M GET x 0.0004/1k + 5k PUT x 0.005/1k | 1.41 |
| CloudFront (frontend + posters) | 80 GB x 0.085 + 3 M HTTPS requests x 0.012/10k | 10.40 |
| Data transfer out (API answers) | 20 GB x 0.09 | 1.80 |
| Cognito Lite | 20 000 MAU: 10 000 free + 10 000 x 0.0055 | 55.00 |
| CloudWatch logs, metrics, alarms | 15 GB x 0.54 + 15 GB stored x 0.028 + 10 alarms x 0.10 + 1 dashboard x 3 | 12.52 |
| NAT Gateway (1, for tasks in private subnets) | 730 h x 0.046 + 20 GB x 0.046 | 34.50 |
| Public IPv4 (NAT gateway) | 730 h x 0.005 | 3.65 |
| Secrets Manager | 3 secrets x 0.40 | 1.20 |
| **Total** | | **522.18** |


### Demo vs production

| | Demo (A) | Production (B) |
|---|---|---|
| Cost | about 22 USD/month | about 522 USD/month |
| Availability | one VM in one AZ; if it stops, everything stops (except Cognito, S3, CloudFront, DynamoDB, Lambda) | 2 AZ for services, database, cache; ALB health checks replace failed tasks |
| Scalability | vertical only (bigger instance) | each service scales on its own (Fargate service auto scaling), DynamoDB on-demand, Redis replica for reads |
| Data safety | PostgreSQL and RabbitMQ on one EBS disk, no backups | RDS automated backups + Multi-AZ standby, Amazon MQ durable storage |
| Operations | `docker compose` through SSM | managed services, rolling deploys |

### Optimization options

- **Messaging:** a 3-node Amazon MQ cluster (mq.m7g.large) would cost about 636 USD/month, so the proposal uses a
  single-instance broker (106 USD) and accepts a short outage on broker failure. Bookings still work then, but in this
  code a message that cannot be published after 2 attempts is only logged (there is no outbox table), so production
  would need an outbox before choosing the single broker. Moving the 5 event types to **SNS + SQS** would cost about 1 USD/month for 500k messages and
  is highly available, but needs code changes (no RabbitMQ topic exchange).
- **Cognito** is the third biggest item (55 USD): it is paid per active user and cannot be optimised much.
- **Compute:** Savings Plans (1 year) cut Fargate by about 20-50%; ARM (Graviton) Fargate tasks are about 20% cheaper.
- **NAT Gateway:** VPC endpoints for S3 and DynamoDB (gateway endpoints are free) reduce NAT traffic; with ECR/CloudWatch
  interface endpoints the NAT gateway could be removed.
- **Caching:** CloudFront could also cache the public search and event-detail GET answers for a few seconds, which
  would reduce Fargate, Redis and API Gateway load.
