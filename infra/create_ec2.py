"""Creates the demo server: one t3.small running docker compose.

Usage:  python infra/create_ec2.py

- secrets: generated here and stored only in SSM Parameter Store (/ticketing/env, SecureString)
- no SSH port: use "aws ssm start-session --target <instance id>"
- security group opens only port 80 (nginx checks the API Gateway secret header)
- an Elastic IP keeps the address the same after a stop/start
"""
import json
import secrets
import time

import boto3

REGION = "eu-north-1"
NAME = "ticketing-demo"
REPO = "https://github.com/erenturkan9090-ui/se4458-final-event-ticketing.git"

account = boto3.client("sts", region_name=REGION).get_caller_identity()["Account"]
ec2 = boto3.client("ec2", region_name=REGION)
iam = boto3.client("iam")
ssm = boto3.client("ssm", region_name=REGION)
logs = boto3.client("logs", region_name=REGION)


def read_local_env():
    values = {}
    for line in open(".env"):
        if "=" in line and not line.startswith("#"):
            k, v = line.strip().split("=", 1)
            values[k] = v
    return values


def put_env_parameter():
    """Cloud secrets are new random values, different from the local ones."""
    try:
        ssm.get_parameter(Name="/ticketing/env")
        print("parameter /ticketing/env already exists, keeping it")
        return
    except ssm.exceptions.ParameterNotFound:
        pass
    local = read_local_env()
    env = {
        "AWS_REGION": REGION,
        "POSTGRES_USER": "events",
        "POSTGRES_PASSWORD": secrets.token_hex(16),
        "POSTGRES_DB": "events",
        "RABBITMQ_USER": "ticketing",
        "RABBITMQ_PASSWORD": secrets.token_hex(16),
        "MEILI_MASTER_KEY": secrets.token_hex(16),
        "COGNITO_USER_POOL_ID": local["COGNITO_USER_POOL_ID"],
        "COGNITO_CLIENT_ID": local["COGNITO_CLIENT_ID"],
        "S3_BUCKET": local["S3_BUCKET"],
        "GATEWAY_SECRET": secrets.token_hex(24),
        "CACHE_ENABLED": "true",
    }
    text = "\n".join(f"{k}={v}" for k, v in env.items()) + "\n"
    ssm.put_parameter(Name="/ticketing/env", Value=text, Type="SecureString", Tier="Standard")
    print("stored /ticketing/env in Parameter Store")


def ensure_instance_profile():
    name = "ticketing-ec2"
    trust = {"Version": "2012-10-17", "Statement": [
        {"Effect": "Allow", "Principal": {"Service": "ec2.amazonaws.com"}, "Action": "sts:AssumeRole"}]}
    tables = ["ticketing-bookings", "ticketing-idempotency", "ticketing-reviews", "ticketing-notifications"]
    table_arns = []
    for t in tables:
        arn = f"arn:aws:dynamodb:{REGION}:{account}:table/{t}"
        table_arns += [arn, arn + "/index/*"]
    policy = {"Version": "2012-10-17", "Statement": [
        {"Effect": "Allow", "Action": ["dynamodb:GetItem", "dynamodb:PutItem", "dynamodb:UpdateItem",
                                       "dynamodb:DeleteItem", "dynamodb:Query"], "Resource": table_arns},
        {"Effect": "Allow", "Action": ["s3:PutObject", "s3:GetObject"],
         "Resource": f"arn:aws:s3:::se4458-ticketing-{account}/posters/*"},
        {"Effect": "Allow", "Action": "ssm:GetParameter",
         "Resource": f"arn:aws:ssm:{REGION}:{account}:parameter/ticketing/*"},
        {"Effect": "Allow", "Action": ["logs:CreateLogStream", "logs:PutLogEvents"],
         "Resource": f"arn:aws:logs:{REGION}:{account}:log-group:/ticketing/*"},
    ]}
    try:
        iam.create_role(RoleName=name, AssumeRolePolicyDocument=json.dumps(trust))
        iam.attach_role_policy(RoleName=name, PolicyArn="arn:aws:iam::aws:policy/AmazonSSMManagedInstanceCore")
        iam.create_instance_profile(InstanceProfileName=name)
        iam.add_role_to_instance_profile(InstanceProfileName=name, RoleName=name)
        time.sleep(15)
    except iam.exceptions.EntityAlreadyExistsException:
        pass
    iam.put_role_policy(RoleName=name, PolicyName="main", PolicyDocument=json.dumps(policy))
    return name


def ensure_log_groups():
    for svc in ["nginx", "event-service", "event-worker", "booking-service", "notification-service", "containers"]:
        group = f"/ticketing/{svc}"
        try:
            logs.create_log_group(logGroupName=group)
        except logs.exceptions.ResourceAlreadyExistsException:
            pass
        logs.put_retention_policy(logGroupName=group, retentionInDays=14)


def ensure_security_group():
    vpc = ec2.describe_vpcs(Filters=[{"Name": "is-default", "Values": ["true"]}])["Vpcs"][0]["VpcId"]
    found = ec2.describe_security_groups(Filters=[{"Name": "group-name", "Values": [NAME]}])["SecurityGroups"]
    if found:
        sg = found[0]["GroupId"]
    else:
        sg = ec2.create_security_group(GroupName=NAME, Description="ticketing demo: only HTTP 80", VpcId=vpc)["GroupId"]
    try:
        ec2.authorize_security_group_ingress(GroupId=sg, IpPermissions=[{
            "IpProtocol": "tcp", "FromPort": 80, "ToPort": 80,
            "IpRanges": [{"CidrIp": "0.0.0.0/0", "Description": "API Gateway to nginx, secret header checked"}]}])
    except ec2.exceptions.ClientError as e:
        if "InvalidPermission.Duplicate" not in str(e):
            raise
    return sg


USER_DATA = f"""#!/bin/bash
set -e
dnf install -y docker git
systemctl enable --now docker
mkdir -p /usr/local/lib/docker/cli-plugins
curl -sSL https://github.com/docker/compose/releases/latest/download/docker-compose-linux-x86_64 \\
     -o /usr/local/lib/docker/cli-plugins/docker-compose
chmod +x /usr/local/lib/docker/cli-plugins/docker-compose
BUILDX=$(curl -s https://api.github.com/repos/docker/buildx/releases/latest | grep -o '"tag_name": *"[^"]*"' | cut -d'"' -f4)
curl -sSL https://github.com/docker/buildx/releases/download/$BUILDX/buildx-$BUILDX.linux-amd64 \\
     -o /usr/local/lib/docker/cli-plugins/docker-buildx
chmod +x /usr/local/lib/docker/cli-plugins/docker-buildx
fallocate -l 2G /swapfile && chmod 600 /swapfile && mkswap /swapfile && swapon /swapfile
echo '/swapfile none swap sw 0 0' >> /etc/fstab
git clone {REPO} /opt/ticketing
cd /opt/ticketing
aws ssm get-parameter --region {REGION} --name /ticketing/env --with-decryption \\
    --query Parameter.Value --output text > .env
chmod 600 .env
docker compose -f docker-compose.yml -f docker-compose.ec2.yml up -d --build
"""


def main():
    put_env_parameter()
    profile = ensure_instance_profile()
    ensure_log_groups()
    sg = ensure_security_group()

    running = ec2.describe_instances(Filters=[{"Name": "tag:Name", "Values": [NAME]},
                                              {"Name": "instance-state-name", "Values": ["pending", "running"]}])
    if running["Reservations"]:
        instance_id = running["Reservations"][0]["Instances"][0]["InstanceId"]
        print("instance already exists:", instance_id)
    else:
        ami = ssm.get_parameter(Name="/aws/service/ami-amazon-linux-latest/al2023-ami-kernel-default-x86_64")
        for attempt in range(5):
            try:
                instance_id = ec2.run_instances(
                    ImageId=ami["Parameter"]["Value"], InstanceType="t3.small", MinCount=1, MaxCount=1,
                    IamInstanceProfile={"Name": profile}, SecurityGroupIds=[sg], UserData=USER_DATA,
                    BlockDeviceMappings=[{"DeviceName": "/dev/xvda",
                                          "Ebs": {"VolumeSize": 20, "VolumeType": "gp3", "DeleteOnTermination": True}}],
                    # hop limit 2 lets the containers reach the instance role credentials (IMDSv2)
                    MetadataOptions={"HttpTokens": "required", "HttpPutResponseHopLimit": 2},
                    TagSpecifications=[{"ResourceType": "instance", "Tags": [{"Key": "Name", "Value": NAME}]}],
                )["Instances"][0]["InstanceId"]
                break
            except ec2.exceptions.ClientError as e:
                if "Invalid IAM Instance Profile" not in str(e):
                    raise
                time.sleep(10)
        print("started", instance_id)
    ec2.get_waiter("instance_running").wait(InstanceIds=[instance_id])

    addresses = ec2.describe_addresses(Filters=[{"Name": "tag:Name", "Values": [NAME]}])["Addresses"]
    if addresses:
        alloc = addresses[0]["AllocationId"]
    else:
        alloc = ec2.allocate_address(Domain="vpc", TagSpecifications=[
            {"ResourceType": "elastic-ip", "Tags": [{"Key": "Name", "Value": NAME}]}])["AllocationId"]
    ec2.associate_address(InstanceId=instance_id, AllocationId=alloc)
    ip = ec2.describe_addresses(AllocationIds=[alloc])["Addresses"][0]["PublicIp"]
    print("instance", instance_id, "elastic ip", ip)


if __name__ == "__main__":
    main()
