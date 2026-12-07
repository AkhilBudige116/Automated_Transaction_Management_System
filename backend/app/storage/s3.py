"""S3-compatible storage (AWS S3, MinIO, R2...). Requires `pip install -r requirements-s3.txt`.

The bucket must be private (block public access). Files are always streamed through the API
behind short-lived signed links, so the bucket never needs public or presigned access.
NOTE: this adapter is not exercised by the automated test-suite (no S3 in CI) - verify it against
your bucket before relying on it.
"""
from __future__ import annotations

from app.config import get_settings
from app.storage import Storage


class S3Storage(Storage):
    def __init__(self) -> None:
        import boto3  # lazy import: optional dependency

        s = get_settings()
        if not s.s3_bucket:
            raise RuntimeError("S3_BUCKET must be set when STORAGE_BACKEND=s3")
        self.bucket = s.s3_bucket
        self.client = boto3.client(
            "s3",
            endpoint_url=s.s3_endpoint_url or None,
            region_name=s.s3_region or None,
            aws_access_key_id=s.s3_access_key_id.get_secret_value() or None,
            aws_secret_access_key=s.s3_secret_access_key.get_secret_value() or None,
        )

    def put(self, key: str, data: bytes) -> None:
        self.client.put_object(Bucket=self.bucket, Key=key, Body=data, ServerSideEncryption="AES256")

    def get(self, key: str) -> bytes:
        return self.client.get_object(Bucket=self.bucket, Key=key)["Body"].read()

    def delete(self, key: str) -> None:
        self.client.delete_object(Bucket=self.bucket, Key=key)

    def healthy(self) -> bool:
        try:
            self.client.head_bucket(Bucket=self.bucket)
            return True
        except Exception:  # noqa: BLE001
            return False
