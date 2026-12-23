"""Publishes frontend/ to a private S3 bucket behind CloudFront (HTTPS).

Usage:  python infra/deploy_frontend.py
First run creates the bucket and the distribution; later runs upload and invalidate.
config.js is written here with the API Gateway URL and Cognito client id.
"""
import json
import mimetypes
import pathlib
import time

import boto3

REGION = "eu-north-1"
account = boto3.client("sts", region_name=REGION).get_caller_identity()["Account"]
BUCKET = f"se4458-ticketing-web-{account}"
COMMENT = "ticketing frontend"

s3 = boto3.client("s3", region_name=REGION)
cf = boto3.client("cloudfront")
apigw = boto3.client("apigatewayv2", region_name=REGION)
ssm = boto3.client("ssm", region_name=REGION)


def ensure_bucket():
    try:
        s3.create_bucket(Bucket=BUCKET, CreateBucketConfiguration={"LocationConstraint": REGION})
    except s3.exceptions.BucketAlreadyOwnedByYou:
        pass
    s3.put_public_access_block(Bucket=BUCKET, PublicAccessBlockConfiguration={
        "BlockPublicAcls": True, "IgnorePublicAcls": True, "BlockPublicPolicy": True, "RestrictPublicBuckets": True})


def ensure_distribution():
    for d in cf.list_distributions().get("DistributionList", {}).get("Items", []):
        if d["Comment"] == COMMENT:
            return d["Id"], d["ARN"], d["DomainName"]
    oac = cf.create_origin_access_control(OriginAccessControlConfig={
        "Name": BUCKET, "SigningProtocol": "sigv4", "SigningBehavior": "always", "OriginAccessControlOriginType": "s3"})
    origin_id = "web-bucket"
    dist = cf.create_distribution(DistributionConfig={
        "CallerReference": str(time.time()),
        "Comment": COMMENT,
        "Enabled": True,
        "DefaultRootObject": "index.html",
        "PriceClass": "PriceClass_100",
        "Origins": {"Quantity": 1, "Items": [{
            "Id": origin_id,
            "DomainName": f"{BUCKET}.s3.{REGION}.amazonaws.com",
            "S3OriginConfig": {"OriginAccessIdentity": ""},
            "OriginAccessControlId": oac["OriginAccessControl"]["Id"],
        }]},
        "DefaultCacheBehavior": {
            "TargetOriginId": origin_id,
            "ViewerProtocolPolicy": "redirect-to-https",
            "CachePolicyId": "658327ea-f89d-4fab-a63d-7e88639e58f6",  # AWS managed "CachingOptimized"
            "Compress": True,
        },
    })["Distribution"]
    return dist["Id"], dist["ARN"], dist["DomainName"]


def allow_cloudfront(dist_arn):
    """Only this CloudFront distribution may read the bucket."""
    policy = {"Version": "2012-10-17", "Statement": [{
        "Effect": "Allow",
        "Principal": {"Service": "cloudfront.amazonaws.com"},
        "Action": "s3:GetObject",
        "Resource": f"arn:aws:s3:::{BUCKET}/*",
        "Condition": {"StringEquals": {"AWS:SourceArn": dist_arn}},
    }]}
    s3.put_bucket_policy(Bucket=BUCKET, Policy=json.dumps(policy))


def upload():
    api = [a for a in apigw.get_apis()["Items"] if a["Name"] == "ticketing-api"][0]["ApiEndpoint"]
    env = dict(line.split("=", 1) for line in
               ssm.get_parameter(Name="/ticketing/env", WithDecryption=True)["Parameter"]["Value"].split())
    config = ("// written by infra/deploy_frontend.py\n"
              f'const CONFIG = {{\n  API_URL: "{api}",\n  COGNITO_REGION: "{REGION}",\n'
              f'  COGNITO_CLIENT_ID: "{env["COGNITO_CLIENT_ID"]}",\n}};\n')
    for path in pathlib.Path("frontend").iterdir():
        body = config.encode() if path.name == "config.js" else path.read_bytes()
        content_type = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        if content_type.startswith("text/") or content_type.endswith("javascript"):
            content_type += "; charset=utf-8"
        s3.put_object(Bucket=BUCKET, Key=path.name, Body=body, ContentType=content_type)
    return api


def main():
    ensure_bucket()
    dist_id, dist_arn, domain = ensure_distribution()
    allow_cloudfront(dist_arn)
    api = upload()
    cf.create_invalidation(DistributionId=dist_id, InvalidationBatch={
        "Paths": {"Quantity": 1, "Items": ["/*"]}, "CallerReference": str(time.time())})
    print("FRONTEND_URL=https://" + domain)
    print("API_URL=" + api)


if __name__ == "__main__":
    main()
