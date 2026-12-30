import hashlib
import os
from pathlib import Path, PurePosixPath
from typing import Protocol
from uuid import uuid4

import boto3


class ObjectStore(Protocol):
    def put(self, key: str, payload: bytes) -> str: ...

    def delete(self, key: str) -> None: ...


def _safe_key(key: str) -> PurePosixPath:
    relative = PurePosixPath(key)
    if relative.is_absolute() or any(part in {"", ".", ".."} for part in relative.parts):
        raise ValueError("Object key must be a safe relative path")
    return relative


class FileObjectStore:
    """Atomic local object storage for development and single-node deployments."""

    def __init__(self, root: Path) -> None:
        self.root = root.expanduser().resolve()
        self.root.mkdir(parents=True, exist_ok=True)

    def put(self, key: str, payload: bytes) -> str:
        relative = _safe_key(key)
        target = self.root.joinpath(*relative.parts).resolve()
        if not target.is_relative_to(self.root):
            raise ValueError("Object key escapes the storage root")

        target.parent.mkdir(parents=True, exist_ok=True)
        if target.exists():
            return target.as_uri()

        temporary = target.with_name(f".{target.name}.{uuid4().hex}.tmp")
        try:
            temporary.write_bytes(payload)
            os.replace(temporary, target)
        finally:
            temporary.unlink(missing_ok=True)
        return target.as_uri()

    def delete(self, key: str) -> None:
        relative = _safe_key(key)
        target = self.root.joinpath(*relative.parts).resolve()
        if not target.is_relative_to(self.root):
            raise ValueError("Object key escapes the storage root")
        target.unlink(missing_ok=True)


class S3ObjectStore:
    """S3-compatible object storage; credentials may come from the AWS provider chain."""

    def __init__(
        self,
        *,
        bucket: str,
        region: str | None = None,
        endpoint_url: str | None = None,
        access_key_id: str | None = None,
        secret_access_key: str | None = None,
        prefix: str = "",
    ) -> None:
        if not bucket.strip():
            raise ValueError("S3 bucket must be configured")
        if bool(access_key_id) != bool(secret_access_key):
            raise ValueError("Both S3 access key and secret key must be configured together")
        self.bucket = bucket
        self.prefix = str(_safe_key(prefix)).strip("/") if prefix.strip("/") else ""
        client_args = {"region_name": region, "endpoint_url": endpoint_url}
        if access_key_id and secret_access_key:
            client_args["aws_access_key_id"] = access_key_id
            client_args["aws_secret_access_key"] = secret_access_key
        self._client = boto3.client("s3", **client_args)

    def put(self, key: str, payload: bytes) -> str:
        relative = _safe_key(key)
        object_key = "/".join(part for part in (self.prefix, str(relative)) if part)
        digest = hashlib.sha256(payload).hexdigest()
        self._client.put_object(
            Bucket=self.bucket,
            Key=object_key,
            Body=payload,
            ContentLength=len(payload),
            Metadata={"sha256": digest},
        )
        return f"s3://{self.bucket}/{object_key}"

    def delete(self, key: str) -> None:
        relative = _safe_key(key)
        object_key = "/".join(part for part in (self.prefix, str(relative)) if part)
        self._client.delete_object(Bucket=self.bucket, Key=object_key)


def create_object_store(settings) -> ObjectStore:
    if settings.object_storage_backend == "file":
        return FileObjectStore(settings.raw_storage_root)
    if settings.object_storage_backend == "s3":
        if not settings.s3_bucket:
            raise ValueError("SATORY_S3_BUCKET is required when S3 storage is enabled")
        return S3ObjectStore(
            bucket=settings.s3_bucket,
            region=settings.s3_region,
            endpoint_url=settings.s3_endpoint_url,
            access_key_id=settings.s3_access_key_id,
            secret_access_key=settings.s3_secret_access_key,
            prefix=settings.s3_prefix,
        )
    raise ValueError("SATORY_OBJECT_STORAGE_BACKEND must be 'file' or 's3'")
