from __future__ import annotations

import os
import sys
from pathlib import Path
from uuid import uuid4

from qdrant_client import QdrantClient, models

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from rag_platform.indexing.index import (
    VECTOR_NAME,
    collection_name,
    ensure_collection,
    set_version_searchable,
    tenant_filter,
    tenant_idf_params,
    verify_server_capability,
)


def main() -> int:
    url = os.environ.get("QDRANT_URL", "http://127.0.0.1:6333")
    api_key = os.environ.get("QDRANT_API_KEY")
    timeout = int(os.environ.get("QDRANT_TIMEOUT_SECONDS", "15"))
    client = QdrantClient(
        url=url,
        api_key=api_key,
        timeout=timeout,
    )
    collection = collection_name(f"verify-{uuid4().hex}")
    tenant_a, tenant_b = uuid4(), uuid4()
    version_a, version_b = uuid4(), uuid4()
    document_a, document_b = uuid4(), uuid4()
    point_a, point_a2, point_b = uuid4(), uuid4(), uuid4()
    checks: list[tuple[str, bool]] = []
    stage = "capability"

    def record(name: str, passed: bool) -> None:
        checks.append((name, passed))
        print(f"{'PASS' if passed else 'FAIL'} {name}")

    try:
        server_version = verify_server_capability(client)
        print(f"Qdrant server version: {server_version}")
        stage = "collection setup"
        ensure_collection(client, name=collection, alias=None, dimension=4)
        record("collection schema and BM25 index", True)
        stage = "fixture upsert"
        client.upsert(
            collection,
            [
                models.PointStruct(
                    id=point_a,
                    vector={VECTOR_NAME: [1.0, 0.0, 0.0, 0.0]},
                    payload={
                        "tenant_id": str(tenant_a),
                        "document_id": str(document_a),
                        "version_id": str(version_a),
                        "chunk_id": str(uuid4()),
                        "chunk_index": 0,
                        "searchable": True,
                        "indexed_at": "2026-12-31T00:00:00+00:00",
                        "text": "running river access control guide",
                    },
                ),
                models.PointStruct(
                    id=point_a2,
                    vector={VECTOR_NAME: [0.9, 0.1, 0.0, 0.0]},
                    payload={
                        "tenant_id": str(tenant_a),
                        "document_id": str(document_a),
                        "version_id": str(version_a),
                        "chunk_id": str(uuid4()),
                        "chunk_index": 1,
                        "searchable": True,
                        "indexed_at": "2026-12-31T00:00:00+00:00",
                        "text": "running water access is carefully controlled",
                    },
                ),
                models.PointStruct(
                    id=point_b,
                    vector={VECTOR_NAME: [1.0, 0.0, 0.0, 0.0]},
                    payload={
                        "tenant_id": str(tenant_b),
                        "document_id": str(document_b),
                        "version_id": str(version_b),
                        "chunk_id": str(uuid4()),
                        "chunk_index": 0,
                        "searchable": True,
                        "indexed_at": "2026-12-31T00:00:00+00:00",
                        "text": "running running running running running running",
                    },
                ),
            ],
            wait=True,
        )
        filter_a = tenant_filter(tenant_a, searchable=True)
        filter_b = tenant_filter(tenant_b, searchable=True)

        stage = "dense tenant isolation"
        dense = client.query_points(
            collection,
            query=[1.0, 0.0, 0.0, 0.0],
            using=VECTOR_NAME,
            query_filter=filter_a,
            limit=10,
        ).points
        record(
            "dense tenant isolation",
            bool(dense) and all((p.payload or {}).get("tenant_id") == str(tenant_a) for p in dense),
        )

        stage = "BM25 text search"
        bm25_query = models.TextQuery(text=models.TextQueryInput(query="run"))
        bm25_before = client.query_points(
            collection,
            query=bm25_query,
            using="text",
            query_filter=filter_a,
            search_params=tenant_idf_params(tenant_a),
            limit=10,
        ).points
        record(
            "BM25 English stemming and tenant filter",
            bool(bm25_before)
            and all((p.payload or {}).get("tenant_id") == str(tenant_a) for p in bm25_before),
        )
        before_scores = {str(point.id): point.score for point in bm25_before}
        client.upsert(
            collection,
            [
                models.PointStruct(
                    id=point_b,
                    vector={VECTOR_NAME: [1.0, 0.0, 0.0, 0.0]},
                    payload={
                        "tenant_id": str(tenant_b),
                        "document_id": str(document_b),
                        "version_id": str(version_b),
                        "chunk_id": str(uuid4()),
                        "chunk_index": 0,
                        "searchable": True,
                        "indexed_at": "2026-12-31T00:00:00+00:00",
                        "text": "run run run run run run run run",
                    },
                )
            ],
            wait=True,
        )
        bm25_after = client.query_points(
            collection,
            query=bm25_query,
            using="text",
            query_filter=filter_a,
            search_params=tenant_idf_params(tenant_a),
            limit=10,
        ).points
        record(
            "BM25 statistics scoped to tenant",
            before_scores == {str(point.id): point.score for point in bm25_after},
        )

        stage = "fused search"
        fused = client.query_points(
            collection,
            prefetch=[
                models.Prefetch(query=[1.0, 0.0, 0.0, 0.0], using=VECTOR_NAME, filter=filter_a),
                models.Prefetch(
                    query=bm25_query,
                    using="text",
                    filter=filter_a,
                    params=tenant_idf_params(tenant_a),
                ),
            ],
            query=models.FusionQuery(fusion=models.Fusion.RRF),
            query_filter=filter_a,
            limit=10,
        ).points
        record(
            "fused tenant isolation",
            bool(fused) and all((p.payload or {}).get("tenant_id") == str(tenant_a) for p in fused),
        )
        stage = "count and scroll"
        count_a = client.count(collection, count_filter=filter_a).count
        count_b = client.count(collection, count_filter=filter_b).count
        record("tenant scoped count", count_a == 2 and count_b == 1)
        scroll, _ = client.scroll(collection, scroll_filter=filter_a, limit=10, with_vectors=False)
        record(
            "tenant scoped scroll",
            len(scroll) == 2
            and all((p.payload or {}).get("tenant_id") == str(tenant_a) for p in scroll),
        )
        stage = "searchable flag"
        set_version_searchable(client, collection, tenant_a, version_a, False)
        hidden = client.count(
            collection, count_filter=tenant_filter(tenant_a, searchable=True)
        ).count
        record("searchable exclusion", hidden == 0)
    except Exception as exc:
        print(f"FAIL stage={stage} exception_class={type(exc).__name__}")
        return 1
    finally:
        if client.collection_exists(collection):
            client.delete_collection(collection)
        client.close()

    return 0 if checks and all(passed for _, passed in checks) else 1


if __name__ == "__main__":
    raise SystemExit(main())
