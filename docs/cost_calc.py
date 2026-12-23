"""Cost calculation for section 8. Prints the two tables used in docs/cost.md.

Prices: AWS Price List API (boto3 `pricing`, region EU (Stockholm) / eu-north-1), read on 2026-12-23,
on-demand, USD, without tax. CloudFront from the CloudFront pricing page (Europe). 1 month = 730 hours.
"""
H = 730

# (component, configuration / usage, list price per month, free tier or credit note, free amount)
demo = [
    ("EC2 t3.small (all containers)", "1 instance x 730 h x 0.0216", 0.0216 * H, "", 0),
    ("Public IPv4 (Elastic IP)", "730 h x 0.005", 0.005 * H, "", 0),
    ("EBS gp3", "20 GB x 0.0836", 20 * 0.0836, "", 0),
    ("API Gateway HTTP API", "0.2 M requests x 1.06/M", 0.2 * 1.06, "", 0),
    ("DynamoDB on-demand (4 tables)", "50k WRU x 0.67/M + 200k RRU x 0.1345/M + 1 GB x 0.269",
     0.05 * 0.67 + 0.2 * 0.1345 + 0.269, "25 GB storage always free", 0.269),
    ("Lambda (reminders)", "31 runs x 0.6 s x 128 MB", 31 * 0.2e-6 + 31 * 0.6 * 0.125 * 0.0000166667,
     "always free 1M requests, 400k GB-s", 31 * 0.2e-6 + 31 * 0.6 * 0.125 * 0.0000166667),
    ("EventBridge Scheduler", "31 invocations", 0.0, "14M invocations free", 0),
    ("S3 (posters, reports, frontend)", "0.1 GB x 0.023 + 20k GET x 0.0004/1k", 0.1 * 0.023 + 20 * 0.0004, "", 0),
    ("CloudFront", "2 GB x 0.085 + 50k HTTPS requests x 0.012/10k", 2 * 0.085 + 5 * 0.012,
     "always free 1 TB + 10M requests", 2 * 0.085 + 5 * 0.012),
    ("Cognito (Lite tier)", "< 50 MAU", 0.0, "first 10 000 MAU free", 0),
    ("CloudWatch Logs", "1 GB ingested x 0.54 + 1 GB stored x 0.028", 0.54 + 0.028, "5 GB ingestion free", 0.54 + 0.028),
    ("SSM Parameter Store (standard)", "1 parameter", 0.0, "standard parameters free", 0),
    ("Data transfer out (API answers)", "2 GB x 0.09", 2 * 0.09, "100 GB / month free", 2 * 0.09),
]

# production workload of section 8 (monthly)
api_requests = 1.0 + 2.0 + 0.05 + 0.45   # search + details + bookings + other calls (organizer, my bookings, reviews...)
prod = [
    ("API Gateway HTTP API", f"{api_requests:.2f} M requests x 1.06/M", api_requests * 1.06),
    ("Application Load Balancer (internal, VPC link)", "730 h x 0.02394 + 1 LCU x 730 h x 0.0076",
     H * 0.02394 + H * 0.0076),
    ("ECS Fargate: 4 services x 2 tasks (2 AZ)", "8 tasks x (0.5 vCPU x 0.0445 + 1 GB x 0.0049) x 730 h",
     8 * (0.5 * 0.0445 + 1 * 0.0049) * H),
    ("Meilisearch on EC2 t4g.medium + 20 GB gp3", "730 h x 0.0344 + 20 x 0.0836", H * 0.0344 + 20 * 0.0836),
    ("RDS PostgreSQL db.t4g.small Multi-AZ", "730 h x 0.065 + 20 GB gp3 x 0.24", H * 0.065 + 20 * 0.24),
    ("ElastiCache Redis cache.t4g.micro primary + replica", "2 x 730 h x 0.02", 2 * H * 0.02),
    ("Amazon MQ RabbitMQ mq.m7g.medium single-instance", "730 h x 0.1454", H * 0.1454),
    ("DynamoDB on-demand", "0.5 M WRU x 0.67 + 2 M RRU x 0.1345 + 3 GB x 0.269 (PITR not included)",
     0.5 * 0.67 + 2 * 0.1345 + 3 * 0.269),
    ("Lambda", "0.5 M invocations x 0.20/M + 31 250 GB-s x 0.0000166667", 0.5 * 0.20 + 31250 * 0.0000166667),
    ("EventBridge Scheduler", "daily schedules, < 14 M invocations", 0.0),
    ("S3 posters", "50 GB x 0.023 + 0.6 M GET x 0.0004/1k + 5k PUT x 0.005/1k", 50 * 0.023 + 600 * 0.0004 + 5 * 0.005),
    ("CloudFront (frontend + posters)", "80 GB x 0.085 + 3 M HTTPS requests x 0.012/10k", 80 * 0.085 + 300 * 0.012),
    ("Data transfer out (API answers)", "20 GB x 0.09", 20 * 0.09),
    ("Cognito Lite", "20 000 MAU: 10 000 free + 10 000 x 0.0055", 10000 * 0.0055),
    ("CloudWatch logs, metrics, alarms", "15 GB x 0.54 + 15 GB stored x 0.028 + 10 alarms x 0.10 + 1 dashboard x 3",
     15 * 0.54 + 15 * 0.028 + 10 * 0.10 + 3),
    ("NAT Gateway (1, for tasks in private subnets)", "730 h x 0.046 + 20 GB x 0.046", H * 0.046 + 20 * 0.046),
    ("Public IPv4 (NAT gateway)", "730 h x 0.005", H * 0.005),
    ("Secrets Manager", "3 secrets x 0.40", 3 * 0.40),
]

print("| Component | Configuration / usage | List price $/month | Free tier | After free tier |")
print("|---|---|---|---|---|")
total = after = 0
for name, usage, price, note, free in demo:
    total += price
    after += price - free
    print(f"| {name} | {usage} | {price:.2f} | {note or '-'} | {price - free:.2f} |")
print(f"| **Total** | | **{total:.2f}** | | **{after:.2f}** |\n")

print("| Component | Configuration / usage | $/month |")
print("|---|---|---|")
ptotal = 0
for name, usage, price in prod:
    ptotal += price
    print(f"| {name} | {usage} | {price:.2f} |")
print(f"| **Total** | | **{ptotal:.2f}** |")
