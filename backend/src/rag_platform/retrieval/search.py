from __future__ import annotations

from dataclasses import dataclass
from typing import Any
from uuid import UUID

from qdrant_client import QdrantClient, models

from rag_platform.indexing.embeddings import EmbeddingResult
from rag_platform.indexing.index import VECTOR_NAME, tenant_filter, tenant_idf_params
from rag_platform.retrieval.types import IndexMismatch, RetrievalOptions


@dataclass(frozen=True)
class PointCandidate:
    point_id: str
    score: float
    payload: dict[str, Any]


@dataclass(frozen=True)
class SearchResults:
    dense: list[PointCandidate]
    bm25: list[PointCandidate]
    fused: list[PointCandidate]


def resolve_collection(client: QdrantClient, alias: str, model_name: str) -> str | None:
    aliases = {item.alias_name: item.collection_name for item in client.get_aliases().aliases}
    physical = aliases.get(alias)
    if physical is None:
        return None
    from rag_platform.indexing.index import collection_name

    if physical != collection_name(model_name):
        raise IndexMismatch()
    return physical


def search_points(
    client: QdrantClient,
    *,
    alias: str,
    tenant_id: UUID,
    query: str,
    embedded: EmbeddingResult,
    options: RetrievalOptions,
    timeout_seconds: int,
) -> tuple[str | None, SearchResults]:
    collection = resolve_collection(client, alias, embedded.model_name)
    if collection is None:
        return None, SearchResults([], [], [])
    scope = tenant_filter(tenant_id, searchable=True)
    text_query = models.TextQuery(text=models.TextQueryInput(query=query))
    bm25_params = tenant_idf_params(tenant_id)

    def rows(points: list[models.ScoredPoint]) -> list[PointCandidate]:
        return [
            PointCandidate(str(point.id), float(point.score), dict(point.payload or {}))
            for point in points
        ]

    if options.mode == "dense":
        response = client.query_points(
            collection,
            query=embedded.vectors[0],
            using=VECTOR_NAME,
            query_filter=scope,
            limit=options.dense_k,
            timeout=timeout_seconds,
        )
        dense = rows(response.points)
        return collection, SearchResults(dense, [], dense[: options.fused_k])
    if options.mode == "bm25":
        response = client.query_points(
            collection,
            query=text_query,
            using="text",
            query_filter=scope,
            search_params=bm25_params,
            limit=options.bm25_k,
            timeout=timeout_seconds,
        )
        bm25 = rows(response.points)
        return collection, SearchResults([], bm25, bm25[: options.fused_k])

    prefetch = [
        models.Prefetch(
            query=embedded.vectors[0],
            using=VECTOR_NAME,
            filter=scope,
            limit=options.dense_k,
        ),
        models.Prefetch(
            query=text_query,
            using="text",
            filter=scope,
            params=bm25_params,
            limit=options.bm25_k,
        ),
    ]
    dense_response = client.query_points(
        collection,
        query=embedded.vectors[0],
        using=VECTOR_NAME,
        query_filter=scope,
        limit=options.dense_k,
        timeout=timeout_seconds,
    )
    bm25_response = client.query_points(
        collection,
        query=text_query,
        using="text",
        query_filter=scope,
        search_params=bm25_params,
        limit=options.bm25_k,
        timeout=timeout_seconds,
    )
    if options.fusion_method == "rrf":
        weights = list(options.rrf_weights) if options.rrf_weights is not None else None
        fusion: models.FusionQuery | models.RrfQuery = models.RrfQuery(
            rrf=models.Rrf(k=options.rrf_k, weights=weights)
        )
    else:
        fusion = models.FusionQuery(fusion=models.Fusion.DBSF)
    fused_response = client.query_points(
        collection,
        prefetch=prefetch,
        query=fusion,
        query_filter=scope,
        limit=options.fused_k,
        timeout=timeout_seconds,
    )
    return collection, SearchResults(
        rows(dense_response.points), rows(bm25_response.points), rows(fused_response.points)
    )


def main() -> None:
    from rag_platform.retrieval.cli import main as cli_main

    cli_main()


if __name__ == "__main__":
    main()
