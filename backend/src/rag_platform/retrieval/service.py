from __future__ import annotations

import asyncio
import logging
import math
import time
from dataclasses import replace
from pathlib import Path
from typing import Any

from qdrant_client import QdrantClient
from sqlalchemy.ext.asyncio import AsyncEngine

from rag_platform.api.dependencies import TenantContext
from rag_platform.core.config import Settings
from rag_platform.indexing.embeddings import FastEmbedder, load_embedder
from rag_platform.retrieval.hydrate import hydrate_candidates
from rag_platform.retrieval.query import normalize_query
from rag_platform.retrieval.rerank import MiniLMReranker
from rag_platform.retrieval.search import PointCandidate, SearchResults, search_points
from rag_platform.retrieval.select import select_context
from rag_platform.retrieval.types import (
    IndexMismatch,
    RetrievalBusy,
    RetrievalChunk,
    RetrievalDiagnostics,
    RetrievalOptions,
    RetrievalResult,
    RetrievalUnavailable,
)

logger = logging.getLogger("rag_platform.retrieval")


def options_from_settings(settings: Settings) -> RetrievalOptions:
    weights: tuple[float, float] | None = None
    if settings.rrf_weights:
        parsed = [float(value.strip()) for value in settings.rrf_weights.split(",")]
        weights = (parsed[0], parsed[1])
    return RetrievalOptions(
        fusion_method=settings.fusion_method,
        dense_k=settings.retrieval_dense_k,
        bm25_k=settings.retrieval_bm25_k,
        fused_k=settings.retrieval_fused_k,
        final_k=settings.retrieval_final_k,
        context_tokens=settings.retrieval_context_tokens,
        reranker=settings.reranker,
        rerank_max_candidates=settings.rerank_max_candidates,
        timeout_seconds=float(settings.retrieval_timeout_seconds),
        rrf_k=settings.rrf_k,
        rrf_weights=weights,
    )


class RetrievalService:
    def __init__(
        self,
        engine: AsyncEngine,
        settings: Settings,
        *,
        client: QdrantClient | None = None,
        embedder: Any | None = None,
        reranker: Any | None = None,
    ) -> None:
        self.engine = engine
        self.settings = settings
        self.client = client or self._make_client(settings)
        self.embedder = embedder
        self.reranker = reranker
        self._cpu_slots = asyncio.Semaphore(settings.retrieval_concurrency)
        self._embedder_lock = asyncio.Lock()
        self._reranker_lock = asyncio.Lock()

    @staticmethod
    def _make_client(settings: Settings) -> QdrantClient:
        key = settings.qdrant_api_key.get_secret_value() if settings.qdrant_api_key else None
        return QdrantClient(
            url=settings.qdrant_url,
            api_key=key,
            timeout=settings.qdrant_timeout_seconds,
        )

    def _load_embedder(self) -> FastEmbedder:
        return load_embedder(self.settings)

    def _load_reranker(self) -> MiniLMReranker:
        return MiniLMReranker(
            Path(self.settings.reranker_model_path), threads=self.settings.embedding_threads
        )

    async def warm_models(self) -> None:
        try:
            self.embedder = await asyncio.to_thread(self._load_embedder)
            if self.settings.reranker == "minilm":
                self.reranker = await asyncio.to_thread(self._load_reranker)
        except Exception as exc:
            logger.warning(
                "retrieval_model_warmup_failed",
                extra={"exception_class": type(exc).__name__},
            )

    async def _cpu_call(self, function: Any, timeout: float) -> Any:
        try:
            await asyncio.wait_for(
                self._cpu_slots.acquire(), timeout=self.settings.retrieval_busy_wait_seconds
            )
        except TimeoutError:
            raise RetrievalBusy() from None
        try:
            return await asyncio.wait_for(asyncio.to_thread(function), timeout=timeout)
        except TimeoutError:
            raise RetrievalUnavailable() from None
        except IndexMismatch:
            raise
        except Exception:
            raise RetrievalUnavailable() from None
        finally:
            self._cpu_slots.release()

    async def retrieve(
        self,
        context: TenantContext,
        query: str,
        options: RetrievalOptions | None = None,
    ) -> RetrievalResult:
        selected_options = options or options_from_settings(self.settings)
        selected_options.validate()
        normalized = normalize_query(query, self.settings.query_max_chars)
        started = time.perf_counter()
        deadline = asyncio.get_running_loop().time() + selected_options.timeout_seconds
        timings: dict[str, float] = {}

        def remaining() -> float:
            seconds = deadline - asyncio.get_running_loop().time()
            if seconds <= 0:
                raise RetrievalUnavailable()
            return seconds

        stage = time.perf_counter()
        embedder = self.embedder
        if embedder is None:
            async with self._embedder_lock:
                embedder = self.embedder
                if embedder is None:
                    embedder = await self._cpu_call(self._load_embedder, remaining())
                    self.embedder = embedder
        embedded = await self._cpu_call(lambda: embedder.embed_query(normalized), remaining())
        if embedded.model_name != self.settings.embedding_model:
            raise IndexMismatch()
        timings["query_embedding"] = time.perf_counter() - stage

        stage = time.perf_counter()
        try:
            collection, search_results = await asyncio.wait_for(
                asyncio.to_thread(
                    search_points,
                    self.client,
                    alias=self.settings.qdrant_collection_alias,
                    tenant_id=context.tenant_id,
                    query=normalized,
                    embedded=embedded,
                    options=selected_options,
                    timeout_seconds=max(1, math.ceil(remaining())),
                ),
                timeout=remaining(),
            )
        except (IndexMismatch, RetrievalUnavailable):
            raise
        except Exception:
            raise RetrievalUnavailable() from None
        timings["qdrant_search"] = time.perf_counter() - stage

        candidates = self._merge_scores(search_results)
        stage = time.perf_counter()
        try:
            hydrated = await asyncio.wait_for(
                hydrate_candidates(
                    self.engine,
                    context,
                    candidates,
                    model_name=embedded.model_name,
                    model_revision=embedded.revision,
                    model_dimension=embedded.dimension,
                    collection=collection or "",
                ),
                timeout=remaining(),
            )
        except IndexMismatch:
            raise
        except Exception:
            raise RetrievalUnavailable() from None
        timings["postgres_hydration"] = time.perf_counter() - stage
        indexed = {str(chunk.chunk_id): chunk for chunk in hydrated}
        ordered = [
            indexed[str(candidate.payload["chunk_id"])]
            for candidate in candidates
            if str(candidate.payload.get("chunk_id", "")) in indexed
        ]
        ordered = self._attach_scores(ordered, search_results)

        reranker_skipped = selected_options.reranker == "none"
        degraded = False
        reranked_count = 0
        if selected_options.reranker == "minilm" and ordered:
            stage = time.perf_counter()
            try:
                reranker = self.reranker
                if reranker is None:
                    async with self._reranker_lock:
                        reranker = self.reranker
                        if reranker is None:
                            reranker = await self._cpu_call(self._load_reranker, remaining())
                            self.reranker = reranker
                candidates_to_rank = ordered[: selected_options.rerank_max_candidates]
                scores = await self._cpu_call(
                    lambda: reranker.rerank(normalized, candidates_to_rank), remaining()
                )
                reranked_count = len(scores)
                ranked = [
                    replace(chunk, rerank_score=score)
                    for chunk, score in zip(candidates_to_rank, scores, strict=True)
                ]
                ranked.sort(key=lambda chunk: float(chunk.rerank_score or 0.0), reverse=True)
                ordered = ranked + ordered[len(candidates_to_rank) :]
            except Exception as exc:
                reranker_skipped = True
                degraded = True
                logger.warning(
                    "retrieval_reranker_degraded",
                    extra={"exception_class": type(exc).__name__},
                )
            timings["reranking"] = time.perf_counter() - stage

        stage = time.perf_counter()
        selected = await self._cpu_call(
            lambda: select_context(
                ordered,
                token_budget=selected_options.context_tokens,
                max_chunks=selected_options.final_k,
                count_tokens=embedder.count_tokens,
                truncate_text=embedder.truncate_text,
            ),
            remaining(),
        )
        timings["context_selection"] = time.perf_counter() - stage
        timings["total"] = time.perf_counter() - started
        return RetrievalResult(
            chunks=selected,
            diagnostics=RetrievalDiagnostics(
                dense_count=len(search_results.dense),
                bm25_count=len(search_results.bm25),
                fused_count=len(search_results.fused),
                hydrated_count=len(hydrated),
                reranked_count=reranked_count,
                selected_count=len(selected),
                timings_seconds=timings,
                reranker_skipped=reranker_skipped,
                degraded=degraded,
            ),
            model_name=embedded.model_name,
            model_revision=embedded.revision,
            collection=collection or self.settings.qdrant_collection_alias,
        )

    @staticmethod
    def _merge_scores(results: SearchResults) -> list[PointCandidate]:
        return results.fused

    @staticmethod
    def _attach_scores(
        chunks: list[RetrievalChunk], results: SearchResults
    ) -> list[RetrievalChunk]:
        dense = {
            str(point.payload.get("chunk_id")): (rank, point.score)
            for rank, point in enumerate(results.dense, 1)
        }
        bm25 = {
            str(point.payload.get("chunk_id")): (rank, point.score)
            for rank, point in enumerate(results.bm25, 1)
        }
        fused = {str(point.payload.get("chunk_id")): point.score for point in results.fused}
        return [
            replace(
                chunk,
                dense_rank=dense.get(str(chunk.chunk_id), (None, None))[0],
                dense_score=dense.get(str(chunk.chunk_id), (None, None))[1],
                bm25_rank=bm25.get(str(chunk.chunk_id), (None, None))[0],
                bm25_score=bm25.get(str(chunk.chunk_id), (None, None))[1],
                fused_score=fused.get(str(chunk.chunk_id)),
            )
            for chunk in chunks
        ]
