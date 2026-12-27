import os
from pathlib import Path

import pytest

from rag_platform.storage.keys import new_storage_key
from rag_platform.storage.oci import OciBlobStore

pytestmark = pytest.mark.oci


@pytest.mark.asyncio
async def test_real_oci_development_bucket_put_stream_list_delete(tmp_path: Path) -> None:
    names = (
        "OCI_S3_ENDPOINT",
        "OCI_S3_REGION",
        "OCI_S3_BUCKET",
        "OCI_S3_ACCESS_KEY",
        "OCI_S3_SECRET_KEY",
    )
    if not all(os.environ.get(name) for name in names):
        pytest.skip("OCI development bucket credentials are not configured.")
    store = OciBlobStore(*(os.environ[name] for name in names))
    source = tmp_path / "phase6-check.pdf"
    source.write_bytes(b"%PDF-Phase6 OCI adapter check")
    key = new_storage_key()
    try:
        await store.put(key, source, source.stat().st_size)
        assert await store.exists(key)
        assert b"".join([chunk async for chunk in store.open_stream(key)]) == source.read_bytes()
        entries, _ = await store.list()
        assert any(item.key == key for item in entries)
    finally:
        await store.delete(key)
    assert not await store.exists(key)
