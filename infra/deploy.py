"""Deploys the latest commit to the EC2 instance through SSM (no SSH).

Usage:  python infra/deploy.py               # git pull + rebuild + restart changed containers
        python infra/deploy.py "<command>"   # run any shell command in /opt/ticketing instead

Example (failure simulation):  python infra/deploy.py "docker compose stop redis"
"""
import sys
import time

import boto3

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

REGION = "eu-north-1"
ssm = boto3.client("ssm", region_name=REGION)
ec2 = boto3.client("ec2", region_name=REGION)

instance = ec2.describe_instances(Filters=[{"Name": "tag:Name", "Values": ["ticketing-demo"]},
                                           {"Name": "instance-state-name", "Values": ["running"]}])
instance_id = instance["Reservations"][0]["Instances"][0]["InstanceId"]

COMPOSE = "docker compose -f docker-compose.yml -f docker-compose.ec2.yml"
DEFAULT = [
    "git pull --ff-only",
    f"aws ssm get-parameter --region {REGION} --name /ticketing/env --with-decryption "
    "--query Parameter.Value --output text > .env",
    f"{COMPOSE} up -d --build --remove-orphans",
    f"{COMPOSE} restart nginx",  # nginx reads its config template only at start
    "docker image prune -f",
    f"{COMPOSE} ps --format '{{{{.Service}}}} {{{{.Status}}}}'",
]
commands = [sys.argv[1].replace("COMPOSE", COMPOSE)] if len(sys.argv) > 1 else DEFAULT

cmd_id = ssm.send_command(
    InstanceIds=[instance_id], DocumentName="AWS-RunShellScript", TimeoutSeconds=1200,
    Parameters={"commands": ["set -e", "cd /opt/ticketing"] + commands, "executionTimeout": ["1200"]},
)["Command"]["CommandId"]
print("running on", instance_id, "...")
while True:
    time.sleep(5)
    result = ssm.get_command_invocation(CommandId=cmd_id, InstanceId=instance_id)
    if result["Status"] not in ("Pending", "InProgress", "Delayed"):
        break
print(result["Status"])
print(result["StandardOutputContent"][-3000:])
if result["StandardErrorContent"].strip():
    print("stderr:", result["StandardErrorContent"][-1500:])
