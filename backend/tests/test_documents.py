from collections.abc import Iterable
from pathlib import Path
from typing import Any

import pytest
from fastapi import Request

from rag_platform.api.documents import (
    _cursor_decode,
    _cursor_encode,
    _stream_upload,
    sanitize_filename,
)
from rag_platform.core.errors import ApiError
from rag_platform.storage.keys import new_storage_key, validate_storage_key
from rag_platform.storage.local import LocalBlobStore


def test_filename_sanitizes_path_controls_and_bidi() -> None:
    assert sanitize_filename("C%3A%5Csecret%5Csafe%20name.pdf") == "safe name.pdf"
    assert sanitize_filename("bad\u202etxt.pdf") == "badtxt.pdf"
    assert sanitize_filename("%FF") == "document.pdf"
    assert sanitize_filename("   ") == "document.pdf"
    assert len(sanitize_filename("x" * 400)) == 255


def test_random_storage_key_validation() -> None:
    key = new_storage_key()
    assert validate_storage_key(key) == key
    for value in ("../secret", "blobs/../secret", "blobs/not-random", "blobs/" + "A" * 32):
        with pytest.raises(ValueError):
            validate_storage_key(value)


def test_cursor_round_trip_and_rejection() -> None:
    from datetime import UTC, datetime
    from uuid import uuid4

    created = datetime.now(UTC)
    document_id = uuid4()
    assert _cursor_decode(_cursor_encode(created, document_id)) == (created, document_id)
    with pytest.raises(ValueError):
        _cursor_decode("not-a-cursor")


def _request(chunks: Iterable[bytes], headers: dict[str, str] | None = None) -> Request:
    remaining = iter(chunks)

    async def receive() -> dict[str, Any]:
        try:
            chunk = next(remaining)
        except StopIteration:
            return {"type": "http.request", "body": b"", "more_body": False}
        return {"type": "http.request", "body": chunk, "more_body": True}

    return Request(
        {
            "type": "http",
            "method": "POST",
            "path": "/api/documents",
            "headers": [(name.encode(), value.encode()) for name, value in (headers or {}).items()],
        },
        receive,
    )


@pytest.mark.asyncio
async def test_upload_stream_checks_signature_and_cap_without_length(tmp_path: Path) -> None:
    target = tmp_path / "upload.tmp"
    size, digest = await _stream_upload(_request([b"%PD", b"F-1.7\nrest"]), target, cap=64)
    assert size == len(b"%PDF-1.7\nrest")
    assert len(digest) == 32
    assert target.read_bytes() == b"%PDF-1.7\nrest"

    with pytest.raises(ApiError) as invalid:
        await _stream_upload(_request([b"not a PDF"]), target, cap=64)
    assert (invalid.value.code, invalid.value.status_code) == ("invalid_file", 422)

    with pytest.raises(ApiError) as too_large:
        await _stream_upload(_request([b"%PDF-123", b"456789"]), target, cap=10)
    assert (too_large.value.code, too_large.value.status_code) == ("payload_too_large", 413)


@pytest.mark.asyncio
async def test_announced_oversize_is_rejected_before_body_read(tmp_path: Path) -> None:
    request = _request([], {"content-length": "100", "content-type": "application/pdf"})
    with pytest.raises(ApiError) as raised:
        await _stream_upload(request, tmp_path / "upload.tmp", cap=50)
    assert (raised.value.code, raised.value.status_code) == ("payload_too_large", 413)


@pytest.mark.asyncio
async def test_local_store_contract_and_root_fence(tmp_path: Path) -> None:
    store = LocalBlobStore(tmp_path / "private")
    source = tmp_path / "source.pdf"
    source.write_bytes(b"%PDF-test bytes")
    key = new_storage_key()
    await store.put(key, source, source.stat().st_size)
    assert await store.exists(key)
    assert b"".join([chunk async for chunk in store.open_stream(key)]) == source.read_bytes()
    items, continuation = await store.list()
    assert continuation is None
    assert [(item.key, item.size) for item in items] == [(key, source.stat().st_size)]
    await store.delete(key)
    await store.delete(key)
    assert not await store.exists(key)
    with pytest.raises(ValueError):
        await store.delete("../escape")
