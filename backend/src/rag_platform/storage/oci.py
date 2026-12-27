import asyncio
import logging
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any, BinaryIO

import boto3  # type: ignore[import-untyped]
from botocore.config import Config  # type: ignore[import-untyped]
from botocore.exceptions import ClientError  # type: ignore[import-untyped]

from rag_platform.storage.base import BlobInfo, BlobSource
from rag_platform.storage.keys import validate_storage_key


class OciBlobStore:
    def __init__(
        self, endpoint: str, region: str, bucket: str, access_key: str, secret_key: str
    ) -> None:
        for logger_name in ("boto3", "botocore", "botocore.credentials", "urllib3"):
            logging.getLogger(logger_name).setLevel(logging.WARNING)
        self.bucket = bucket
        self.client = boto3.client(
            "s3",
            endpoint_url=endpoint,
            region_name=region,
            aws_access_key_id=access_key,
            aws_secret_access_key=secret_key,
            config=Config(
                signature_version="s3v4",
                s3={"addressing_style": "path"},
                connect_timeout=5,
                read_timeout=30,
                retries={"mode": "standard", "max_attempts": 3},
                request_checksum_calculation="when_required",
                response_checksum_validation="when_required",
            ),
        )

    async def put(self, key: str, source: BlobSource, size: int) -> None:
        safe = validate_storage_key(key)

        def upload() -> None:
            if isinstance(source, Path):
                with source.open("rb") as body:
                    self.client.put_object(
                        Bucket=self.bucket,
                        Key=safe,
                        Body=body,
                        ContentLength=size,
                        ContentType="application/pdf",
                    )
                return
            stream: BinaryIO = source
            self.client.put_object(
                Bucket=self.bucket,
                Key=safe,
                Body=stream,
                ContentLength=size,
                ContentType="application/pdf",
            )

        await asyncio.to_thread(upload)

    async def open_stream(self, key: str) -> AsyncIterator[bytes]:
        response: Any = await asyncio.to_thread(
            self.client.get_object, Bucket=self.bucket, Key=validate_storage_key(key)
        )
        body: Any = response["Body"]
        try:
            while chunk := await asyncio.to_thread(body.read, 64 * 1024):
                yield chunk
        finally:
            await asyncio.to_thread(body.close)

    async def delete(self, key: str) -> None:
        await asyncio.to_thread(
            self.client.delete_object, Bucket=self.bucket, Key=validate_storage_key(key)
        )

    async def exists(self, key: str) -> bool:
        try:
            await asyncio.to_thread(
                self.client.head_object, Bucket=self.bucket, Key=validate_storage_key(key)
            )
        except ClientError as exc:
            if exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode") == 404:
                return False
            raise
        return True

    async def list(self, continuation: str | None = None) -> tuple[list[BlobInfo], str | None]:
        kwargs: dict[str, Any] = {"Bucket": self.bucket, "Prefix": "blobs/", "MaxKeys": 1000}
        if continuation:
            kwargs["ContinuationToken"] = continuation
        response: Any = await asyncio.to_thread(self.client.list_objects_v2, **kwargs)
        items: list[BlobInfo] = []
        for item in response.get("Contents", []):
            try:
                key = validate_storage_key(item["Key"])
            except (KeyError, TypeError, ValueError):
                continue
            items.append(BlobInfo(key, item["Size"], item["LastModified"].timestamp()))
        token = response.get("NextContinuationToken") if response.get("IsTruncated") else None
        return items, token
