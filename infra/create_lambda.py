"""Deploys the reminder Lambda and its daily EventBridge Scheduler schedule.

Usage:  python infra/create_lambda.py
Running it again updates the code.
"""
import io
import json
import time
import zipfile

import boto3

REGION = "eu-north-1"
FUNCTION = "ticketing-upcoming-reminders"
SCHEDULE = "ticketing-daily-reminders"

account = boto3.client("sts", region_name=REGION).get_caller_identity()["Account"]
bucket = f"se4458-ticketing-{account}"
iam = boto3.client("iam")
lam = boto3.client("lambda", region_name=REGION)
logs = boto3.client("logs", region_name=REGION)
scheduler = boto3.client("scheduler", region_name=REGION)


def ensure_role(name, service, policy):
    trust = {"Version": "2012-10-17", "Statement": [
        {"Effect": "Allow", "Principal": {"Service": service}, "Action": "sts:AssumeRole"}]}
    try:
        arn = iam.create_role(RoleName=name, AssumeRolePolicyDocument=json.dumps(trust))["Role"]["Arn"]
        time.sleep(10)  # new IAM roles need a few seconds before they can be used
    except iam.exceptions.EntityAlreadyExistsException:
        arn = iam.get_role(RoleName=name)["Role"]["Arn"]
    iam.put_role_policy(RoleName=name, PolicyName="main", PolicyDocument=json.dumps(policy))
    return arn


def table_arn(name):
    return f"arn:aws:dynamodb:{REGION}:{account}:table/{name}"


lambda_role = ensure_role("ticketing-reminder-lambda", "lambda.amazonaws.com", {
    "Version": "2012-10-17",
    "Statement": [
        {"Effect": "Allow", "Action": "dynamodb:Query",
         "Resource": table_arn("ticketing-bookings") + "/index/by_event_date"},
        {"Effect": "Allow", "Action": "dynamodb:PutItem", "Resource": table_arn("ticketing-notifications")},
        {"Effect": "Allow", "Action": "s3:PutObject", "Resource": f"arn:aws:s3:::{bucket}/reports/*"},
        {"Effect": "Allow", "Action": ["logs:CreateLogStream", "logs:PutLogEvents"],
         "Resource": f"arn:aws:logs:{REGION}:{account}:log-group:/aws/lambda/{FUNCTION}:*"},
    ],
})

buf = io.BytesIO()
with zipfile.ZipFile(buf, "w") as z:
    z.write("lambdas/reminder/handler.py", "handler.py")
code = buf.getvalue()

env = {"Variables": {"BOOKINGS_TABLE": "ticketing-bookings", "NOTIFICATIONS_TABLE": "ticketing-notifications",
                     "REPORT_BUCKET": bucket}}
try:
    lam.get_function(FunctionName=FUNCTION)
    lam.update_function_code(FunctionName=FUNCTION, ZipFile=code)
    lam.get_waiter("function_updated").wait(FunctionName=FUNCTION)
    lam.update_function_configuration(FunctionName=FUNCTION, Environment=env)
    print("updated", FUNCTION)
except lam.exceptions.ResourceNotFoundException:
    try:
        logs.create_log_group(logGroupName=f"/aws/lambda/{FUNCTION}")
    except logs.exceptions.ResourceAlreadyExistsException:
        pass
    logs.put_retention_policy(logGroupName=f"/aws/lambda/{FUNCTION}", retentionInDays=30)
    for attempt in range(6):
        try:
            lam.create_function(FunctionName=FUNCTION, Runtime="python3.13", Role=lambda_role,
                                Handler="handler.handler", Code={"ZipFile": code}, Timeout=60,
                                MemorySize=128, Environment=env)
            break
        except lam.exceptions.InvalidParameterValueException:
            time.sleep(5)  # role not visible to Lambda yet
    lam.get_waiter("function_active").wait(FunctionName=FUNCTION)
    print("created", FUNCTION)

function_arn = lam.get_function(FunctionName=FUNCTION)["Configuration"]["FunctionArn"]

scheduler_role = ensure_role("ticketing-scheduler", "scheduler.amazonaws.com", {
    "Version": "2012-10-17",
    "Statement": [{"Effect": "Allow", "Action": "lambda:InvokeFunction", "Resource": function_arn}],
})

schedule = dict(
    Name=SCHEDULE,
    ScheduleExpression="cron(0 9 * * ? *)",
    ScheduleExpressionTimezone="Europe/Istanbul",
    FlexibleTimeWindow={"Mode": "OFF"},
    Target={"Arn": function_arn, "RoleArn": scheduler_role, "Input": "{}",
            "RetryPolicy": {"MaximumRetryAttempts": 3, "MaximumEventAgeInSeconds": 3600}},
)
try:
    scheduler.create_schedule(**schedule)
    print("created schedule", SCHEDULE)
except scheduler.exceptions.ConflictException:
    scheduler.update_schedule(**schedule)
    print("updated schedule", SCHEDULE)
