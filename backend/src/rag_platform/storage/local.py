import asyncio
import os
import tempfile
from collections.abc import AsyncIterator
from contextlib import nullcontext
from pathlib import Path

from rag_platform.storage.base import BlobInfo, BlobSource
from rag_platform.storage.keys import validate_storage_key


class LocalBlobStore:
    def __init__(self, root: str | Path) -> None:
        self.root = Path(root).resolve()
        self.root.mkdir(parents=True, exist_ok=True)

    def _path(self, key: str) -> Path:
        path = (self.root / validate_storage_key(key)).resolve()
        if not path.is_relative_to(self.root):
            raise ValueError("Storage key escapes the configured root.")
        return path

    async def put(self, key: str, source: BlobSource, size: int) -> None:
        await asyncio.to_thread(self._put, key, source, size)

    def _put(self, key: str, source: BlobSource, size: int) -> None:
        target = self._path(key)
        target.parent.mkdir(parents=True, exist_ok=True)
        fd, temporary_name = tempfile.mkstemp(prefix=".upload-", dir=target.parent)
        try:
            input_context = source.open("rb") if isinstance(source, Path) else nullcontext(source)
            with os.fdopen(fd, "wb") as target_file, input_context as source_file:
                remaining = size
                while remaining:
                    chunk = source_file.read(min(1024 * 1024, remaining))
                    if not chunk:
                        raise ValueError("Upload file changed while being stored.")
                    target_file.write(chunk)
                    remaining -= len(chunk)
            os.replace(temporary_name, target)
        finally:
            if os.path.exists(temporary_name):
                os.unlink(temporary_name)

    async def open_stream(self, key: str) -> AsyncIterator[bytes]:
        with self._path(key).open("rb") as stream:
            while chunk := await asyncio.to_thread(stream.read, 64 * 1024):
                yield chunk

    async def delete(self, key: str) -> None:
        await asyncio.to_thread(self._path(key).unlink, missing_ok=True)

    async def exists(self, key: str) -> bool:
        return await asyncio.to_thread(self._path(key).is_file)

    async def list(self, continuation: str | None = None) -> tuple[list[BlobInfo], str | None]:
        def scan() -> tuple[list[BlobInfo], str | None]:
            result: list[BlobInfo] = []
            directory = self.root / "blobs"
            if not directory.exists():
                return [], None
            for path in directory.iterdir():
                key = f"blobs/{path.name}"
                try:
                    validate_storage_key(key)
                    info = path.stat()
                except (ValueError, OSError):
                    continue
                if path.is_file():
                    result.append(BlobInfo(key, info.st_size, info.st_mtime))
            result.sort(key=lambda item: item.key)
            if continuation is not None:
                result = [item for item in result if item.key > continuation]
            page = result[:1000]
            next_token = page[-1].key if len(result) > 1000 else None
            return page, next_token

        return await asyncio.to_thread(scan)
