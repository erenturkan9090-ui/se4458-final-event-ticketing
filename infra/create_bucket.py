"""Creates the private S3 bucket for event posters and daily reports.

Usage:  python infra/create_bucket.py
"""
import boto3

REGION = "eu-north-1"
ACCOUNT = boto3.client("sts", region_name=REGION).get_caller_identity()["Account"]
BUCKET = f"se4458-ticketing-{ACCOUNT}"

s3 = boto3.client("s3", region_name=REGION)

try:
    s3.create_bucket(Bucket=BUCKET, CreateBucketConfiguration={"LocationConstraint": REGION})
except s3.exceptions.BucketAlreadyOwnedByYou:
    pass

# nothing in this bucket is public; images are shown with short-lived presigned URLs
s3.put_public_access_block(
    Bucket=BUCKET,
    PublicAccessBlockConfiguration={
        "BlockPublicAcls": True,
        "IgnorePublicAcls": True,
        "BlockPublicPolicy": True,
        "RestrictPublicBuckets": True,
    },
)

print("S3_BUCKET=" + BUCKET)
