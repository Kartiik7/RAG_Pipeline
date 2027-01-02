from __future__ import annotations

import os
from uuid import uuid4

import pytest
from qdrant_client import QdrantClient

from rag_platform.indexing.embeddings import FakeEmbedder
from rag_platform.indexing.index import (
    collection_name,
    ensure_collection,
    set_version_searchable,
    upsert_chunks,
)
from rag_platform.retrieval.search import search_points
from rag_platform.retrieval.types import RetrievalOptions


def _client() -> QdrantClient:
    return QdrantClient(
        url=os.environ.get("QDRANT_URL", "http://127.0.0.1:6333"),
        api_key=os.environ.get("QDRANT_API_KEY"),
        timeout=5,
    )


def _write_version(
    client: QdrantClient,
    *,
    collection: str,
    tenant_id: object,
    text: str,
    embedder: FakeEmbedder,
    searchable: bool,
) -> None:
    document_id, version_id, chunk_id = uuid4(), uuid4(), uuid4()
    vector = embedder.embed([text])
    upsert_chunks(
        client,
        collection=collection,
        tenant_id=tenant_id,  # type: ignore[arg-type]
        document_id=document_id,
        version_id=version_id,
        chunk_ids=[chunk_id],
        chunk_indexes=[0],
        texts=[text],
        embeddings=vector,
        batch_size=1,
    )
    if searchable:
        set_version_searchable(client, collection, tenant_id, version_id, True)  # type: ignore[arg-type]


@pytest.mark.qdrant
def test_retrieval_modes_tenant_filter_and_tenant_bm25_statistics() -> None:
    client = _client()
    embedder = FakeEmbedder()
    collection = collection_name(embedder.model_name)
    alias = f"retrieval-test-{uuid4().hex}"
    tenant_a, tenant_b = uuid4(), uuid4()
    query = "annual vacation days employees"
    try:
        ensure_collection(client, name=collection, alias=alias, dimension=embedder.dimension)
        _write_version(
            client,
            collection=collection,
            tenant_id=tenant_a,
            text="Employees receive eighteen annual vacation days.",
            embedder=embedder,
            searchable=True,
        )
        options = RetrievalOptions(dense_k=5, bm25_k=5, fused_k=5, final_k=3)
        query_result = embedder.embed_query(query)
        _, before = search_points(
            client,
            alias=alias,
            tenant_id=tenant_a,
            query=query,
            embedded=query_result,
            options=options,
            timeout_seconds=5,
        )
        before_scores = [(item.point_id, item.score) for item in before.bm25]
        assert before.fused
        assert all(point.payload["tenant_id"] == str(tenant_a) for point in before.fused)

        _write_version(
            client,
            collection=collection,
            tenant_id=tenant_b,
            text="Employees receive ninety nine annual vacation days.",
            embedder=embedder,
            searchable=True,
        )
        _write_version(
            client,
            collection=collection,
            tenant_id=tenant_a,
            text="Employees receive unlimited annual vacation days.",
            embedder=embedder,
            searchable=False,
        )
        _, after = search_points(
            client,
            alias=alias,
            tenant_id=tenant_a,
            query=query,
            embedded=query_result,
            options=options,
            timeout_seconds=5,
        )
        assert before_scores == [(item.point_id, item.score) for item in after.bm25]
        assert all(point.payload["tenant_id"] == str(tenant_a) for point in after.dense)
        assert all(point.payload["tenant_id"] == str(tenant_a) for point in after.bm25)
        assert all(
            point.payload["text"] != "Employees receive unlimited annual vacation days."
            for point in after.fused
        )

        dense_options = RetrievalOptions(mode="dense", dense_k=1, fused_k=1, reranker="none")
        _, dense = search_points(
            client,
            alias=alias,
            tenant_id=tenant_a,
            query=query,
            embedded=query_result,
            options=dense_options,
            timeout_seconds=5,
        )
        bm25_options = RetrievalOptions(mode="bm25", bm25_k=1, fused_k=1, reranker="none")
        _, bm25 = search_points(
            client,
            alias=alias,
            tenant_id=tenant_a,
            query=query,
            embedded=query_result,
            options=bm25_options,
            timeout_seconds=5,
        )
        dbsf_options = RetrievalOptions(fusion_method="dbsf", fused_k=2)
        _, dbsf = search_points(
            client,
            alias=alias,
            tenant_id=tenant_a,
            query=query,
            embedded=query_result,
            options=dbsf_options,
            timeout_seconds=5,
        )
        assert len(dense.fused) <= 1
        assert len(bm25.fused) <= 1
        assert len(dbsf.fused) <= 2
    finally:
        client.delete_collection(collection)
        client.close()
