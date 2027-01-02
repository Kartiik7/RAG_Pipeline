from __future__ import annotations

import os
from pathlib import Path
from typing import cast
from uuid import uuid4

import pytest
from pydantic import SecretStr
from qdrant_client import QdrantClient, models

from rag_platform.core.config import WorkerSettings
from rag_platform.indexing.embeddings import (
    EmbeddingFailure,
    FakeEmbedder,
    load_embedder,
)
from rag_platform.indexing.index import (
    IndexFailure,
    collection_name,
    count_version,
    delete_document,
    ensure_collection,
    point_id,
    switch_alias,
    tenant_filter,
    upsert_chunks,
    verify_server_capability,
)


@pytest.mark.unit
def test_fake_embedder_is_deterministic_and_small() -> None:
    embedder = FakeEmbedder()
    first = embedder.embed(["tenant-scoped content", "different text"])
    second = embedder.embed(["tenant-scoped content", "different text"])

    assert first == second
    assert first.dimension == 8
    assert len(first.vectors) == 2
    assert all(len(vector) == 8 for vector in first.vectors)
    assert first.vectors[0] != first.vectors[1]


@pytest.mark.unit
@pytest.mark.parametrize("text", ["", "  ", "one two three four five"])
def test_fake_embedder_rejects_empty_and_over_limit_text(text: str) -> None:
    with pytest.raises(EmbeddingFailure):
        FakeEmbedder(token_limit=4).embed([text])


@pytest.mark.embed
def test_real_embedding_model_is_offline_deterministic_and_batch_equivalent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    model_path = Path(os.environ.get("EMBEDDING_MODEL_PATH", ".data/models/embedding"))
    monkeypatch.setenv("HF_HUB_OFFLINE", "1")
    monkeypatch.setenv("TRANSFORMERS_OFFLINE", "1")
    settings = WorkerSettings(
        environment="test",
        worker_database_url=SecretStr("postgresql+psycopg://rag_worker:not-used@127.0.0.1/unused"),
        embedding_model_path=str(model_path),
    )
    embedder = load_embedder(settings)
    texts = ["Phase 8 keeps model output local.", "A second document passage for batching."]

    batch = embedder.embed(texts)
    individual = [embedder.embed([text]).vectors[0] for text in texts]

    assert batch.model_name == "BAAI/bge-small-en-v1.5"
    assert batch.dimension == 384
    assert len(batch.revision) == 40
    assert len(batch.vectors) == len(texts)
    for actual, expected in zip(batch.vectors, individual, strict=True):
        assert actual == pytest.approx(expected, abs=1e-5)

    with pytest.raises(EmbeddingFailure):
        embedder.embed(["  "])
    with pytest.raises(EmbeddingFailure):
        embedder.embed(["token " * 600])


@pytest.mark.unit
def test_tenant_filter_and_point_ids_require_stable_scope() -> None:
    tenant = uuid4()
    version = uuid4()
    assert point_id(version, 4) == point_id(version, 4)
    assert point_id(version, 4) != point_id(version, 5)
    assert tenant_filter(tenant, version_id=version).must is not None
    with pytest.raises(ValueError):
        tenant_filter(None)  # type: ignore[arg-type]


def _qdrant() -> QdrantClient:
    url = os.environ.get("QDRANT_URL", "http://127.0.0.1:6333")
    return QdrantClient(url=url, api_key=os.environ.get("QDRANT_API_KEY"), timeout=5)


@pytest.mark.qdrant
def test_collection_layout_tenant_isolation_and_idempotent_upsert() -> None:
    client = _qdrant()
    name = collection_name(f"test-{uuid4().hex}")
    replacement = collection_name(f"test-replacement-{uuid4().hex}")
    alias = f"test-active-{uuid4().hex}"
    tenant_a, tenant_b = uuid4(), uuid4()
    document_a, document_b = uuid4(), uuid4()
    version_a, version_b = uuid4(), uuid4()
    chunk_a, chunk_b = uuid4(), uuid4()
    embedder = FakeEmbedder()
    try:
        assert verify_server_capability(client).startswith("1.20")
        ensure_collection(client, name=name, alias=alias, dimension=8)
        ensure_collection(client, name=name, alias=alias, dimension=8)
        schema = client.get_collection(name).payload_schema
        tenant_index = cast(models.KeywordIndexParams, schema["tenant_id"].params)
        assert tenant_index.is_tenant is True
        assert schema["text"].data_type == models.PayloadSchemaType.TEXT
        with pytest.raises(IndexFailure):
            ensure_collection(client, name=name, alias=alias, dimension=7)
        client.create_collection(
            replacement,
            vectors_config={"dense": models.VectorParams(size=8, distance=models.Distance.COSINE)},
        )
        switch_alias(client, alias, replacement)
        aliases = {item.alias_name: item.collection_name for item in client.get_aliases().aliases}
        assert aliases[alias] == replacement
        switch_alias(client, alias, name)
        result = embedder.embed(["tenant alpha searchable text", "tenant beta distinct content"])
        for tenant, document, version, chunk, text, vector in [
            (
                tenant_a,
                document_a,
                version_a,
                chunk_a,
                "tenant alpha searchable text",
                result.vectors[0],
            ),
            (
                tenant_b,
                document_b,
                version_b,
                chunk_b,
                "tenant beta distinct content",
                result.vectors[1],
            ),
        ]:
            upsert_chunks(
                client,
                collection=name,
                tenant_id=tenant,
                document_id=document,
                version_id=version,
                chunk_ids=[chunk],
                chunk_indexes=[0],
                texts=[text],
                embeddings=type(result)(
                    [vector], result.model_name, result.revision, result.dimension
                ),
                batch_size=1,
            )
        upsert_chunks(
            client,
            collection=name,
            tenant_id=tenant_a,
            document_id=document_a,
            version_id=version_a,
            chunk_ids=[chunk_a],
            chunk_indexes=[0],
            texts=["tenant alpha searchable text"],
            embeddings=embedder.embed(["tenant alpha searchable text"]),
            batch_size=1,
        )
        assert count_version(client, name, tenant_a, version_a) == 1
        assert count_version(client, name, tenant_b, version_a) == 0
        record, _ = client.scroll(
            name,
            scroll_filter=tenant_filter(tenant_a, version_id=version_a),
            limit=1,
            with_payload=True,
            with_vectors=False,
        )
        payload = record[0].payload or {}
        assert set(payload) == {
            "tenant_id",
            "document_id",
            "version_id",
            "chunk_id",
            "chunk_index",
            "searchable",
            "indexed_at",
            "text",
        }
        assert payload["searchable"] is False
        delete_document(client, name, tenant_a, document_a)
        assert count_version(client, name, tenant_a, version_a) == 0
        assert count_version(client, name, tenant_b, version_b) == 1
    finally:
        if client.collection_exists(replacement):
            client.delete_collection(replacement)
        client.delete_collection(name)
        client.close()
