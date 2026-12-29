"""One bucket in S3-compatible storage. boto3 blocks, so it runs in threads."""

import asyncio
import base64
import hashlib
from collections.abc import Callable, Iterator
from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

from app.core.config import settings

if TYPE_CHECKING:
    from types_boto3_s3 import S3Client

_CHUNK_BYTES = 256 * 1024


class FileStorageError(Exception):
    """The storage could not be reached, or refused the request."""


class FileMissingError(FileStorageError):
    """There is no file under that key."""


class Bucket:
    def __init__(
        self, *, endpoint_url: str, name: str, access_key_id: str, secret_key: str
    ) -> None:
        self._name = name
        self._client: S3Client = boto3.client(  # pyright: ignore[reportUnknownMemberType]
            "s3",
            endpoint_url=endpoint_url,
            region_name="auto",
            aws_access_key_id=access_key_id,
            aws_secret_access_key=secret_key,
            config=Config(
                signature_version="s3v4",
                connect_timeout=10,
                read_timeout=60,
                retries={"mode": "standard", "max_attempts": 3},
                # Newer checksums that other S3-compatible services may refuse.
                request_checksum_calculation="when_required",
                response_checksum_validation="when_required",
            ),
        )

    async def put(self, key: str, data: bytes) -> None:
        def put() -> None:
            # The storage refuses the file if it doesn't arrive with this checksum.
            md5 = hashlib.md5(data, usedforsecurity=False).digest()
            self._client.put_object(
                Bucket=self._name,
                Key=key,
                Body=data,
                ContentType="application/pdf",
                ContentMD5=base64.b64encode(md5).decode(),
            )

        await _run(put)

    async def read(self, key: str) -> bytes:
        def read() -> bytes:
            return self._client.get_object(Bucket=self._name, Key=key)["Body"].read()

        return await _run(read)

    async def stream(self, key: str) -> tuple[int, Iterator[bytes]]:
        """The size of a file, and its content in pieces."""

        def open_file() -> tuple[int, Iterator[bytes]]:
            file = self._client.get_object(Bucket=self._name, Key=key)
            return file["ContentLength"], file["Body"].iter_chunks(_CHUNK_BYTES)

        return await _run(open_file)

    async def download(self, key: str, path: Path) -> None:
        def download() -> None:
            self._client.download_file(self._name, key, str(path))

        await _run(download)

    async def delete(self, key: str) -> None:
        """Delete a file. Not an error if it is already gone."""

        def delete() -> None:
            self._client.delete_object(Bucket=self._name, Key=key)

        await _run(delete)

    async def delete_folder(self, prefix: str) -> None:
        """Delete every file whose key starts with ``prefix``, which ends in "/"."""
        if not prefix.strip("/") or not prefix.endswith("/"):
            raise ValueError(f"Not a folder: {prefix!r}")

        def delete_folder() -> None:
            pages = self._client.get_paginator("list_objects_v2")
            for page in pages.paginate(Bucket=self._name, Prefix=prefix):
                # One by one: deleting many at once needs a checksum header that
                # not every S3-compatible service takes.
                for file in page.get("Contents", []):
                    self._client.delete_object(Bucket=self._name, Key=file["Key"])  # pyright: ignore[reportTypedDictNotRequiredAccess]

        await _run(delete_folder)


async def _run[Result](call: Callable[[], Result]) -> Result:
    try:
        return await asyncio.to_thread(call)
    except ClientError as exc:
        # A missing file is "NoSuchKey" when reading, plain "404" otherwise.
        if exc.response.get("Error", {}).get("Code") in ("NoSuchKey", "404"):
            raise FileMissingError(str(exc)) from exc
        raise FileStorageError(str(exc)) from exc
    except BotoCoreError as exc:
        raise FileStorageError(str(exc)) from exc


@lru_cache(maxsize=1)
def paper_files() -> Bucket | None:
    """The bucket for papers, or None while file hosting isn't set up."""
    if not settings.files_hosted:
        return None
    return Bucket(
        endpoint_url=settings.FILES_ENDPOINT_URL,
        name=settings.FILES_BUCKET,
        access_key_id=settings.FILES_ACCESS_KEY_ID,
        secret_key=settings.FILES_SECRET_ACCESS_KEY,
    )
