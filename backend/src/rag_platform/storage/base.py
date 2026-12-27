from collections.abc import AsyncIterator
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO, Protocol

BlobSource = Path | BinaryIO


@dataclass(frozen=True)
class BlobInfo:
    key: str
    size: int
    last_modified: float


class BlobStore(Protocol):
    async def put(self, key: str, source: BlobSource, size: int) -> None: ...

    def open_stream(self, key: str) -> AsyncIterator[bytes]: ...

    async def delete(self, key: str) -> None: ...

    async def exists(self, key: str) -> bool: ...

    async def list(self, continuation: str | None = None) -> tuple[list[BlobInfo], str | None]: ...
