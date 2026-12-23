"""Event posters in a private S3 bucket. The database keeps only the object key."""
import uuid

import boto3
from botocore.config import Config

from . import config

# regional endpoint + SigV4, otherwise presigned links are signed for the wrong region
s3 = boto3.client(
    "s3",
    region_name=config.AWS_REGION,
    endpoint_url=f"https://s3.{config.AWS_REGION}.amazonaws.com",
    config=Config(signature_version="s3v4"),
)

ALLOWED_TYPES = {"image/jpeg": "jpg", "image/png": "png", "image/webp": "webp"}
MAX_BYTES = 5 * 1024 * 1024


def upload_poster(event_id, data, content_type):
    key = f"posters/{event_id}/{uuid.uuid4().hex}.{ALLOWED_TYPES[content_type]}"
    s3.put_object(Bucket=config.S3_BUCKET, Key=key, Body=data, ContentType=content_type)
    return key


def poster_url(key, seconds=3600):
    """Short-lived link, because the bucket itself is not public."""
    if not key:
        return None
    return s3.generate_presigned_url("get_object", Params={"Bucket": config.S3_BUCKET, "Key": key},
                                     ExpiresIn=seconds)
