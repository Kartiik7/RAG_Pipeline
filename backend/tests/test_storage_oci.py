from pathlib import Path

import pytest
from moto import mock_aws

from rag_platform.storage.keys import new_storage_key
from rag_platform.storage.oci import OciBlobStore


@pytest.mark.asyncio
async def test_oci_adapter_contract_against_moto(tmp_path: Path) -> None:
    with mock_aws():
        store = OciBlobStore(
            "https://s3.amazonaws.com", "us-east-1", "private-test", "test-access", "test-secret"
        )
        store.client.create_bucket(Bucket="private-test")
        source = tmp_path / "known.pdf"
        source.write_bytes(b"%PDF-moto contract")
        key = new_storage_key()
        await store.put(key, source, source.stat().st_size)
        assert await store.exists(key)
        assert b"".join([chunk async for chunk in store.open_stream(key)]) == source.read_bytes()
        items, token = await store.list()
        assert token is None
        assert [(item.key, item.size) for item in items] == [(key, source.stat().st_size)]
        await store.delete(key)
        await store.delete(key)
        assert not await store.exists(key)
