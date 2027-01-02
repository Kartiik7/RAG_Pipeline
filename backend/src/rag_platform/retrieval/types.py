from __future__ import annotations

from dataclasses import dataclass
from typing import Literal
from uuid import UUID

SearchMode = Literal["hybrid", "dense", "bm25"]


class RetrievalUnavailable(RuntimeError):
    code = "retrieval_unavailable"

    def __init__(self) -> None:
        super().__init__(self.code)


class RetrievalBusy(RuntimeError):
    code = "retrieval_busy"

    def __init__(self) -> None:
        super().__init__(self.code)


class IndexMismatch(RuntimeError):
    code = "index_mismatch"

    def __init__(self) -> None:
        super().__init__(self.code)


@dataclass(frozen=True)
class RetrievalOptions:
    mode: SearchMode = "hybrid"
    fusion_method: Literal["rrf", "dbsf"] = "rrf"
    dense_k: int = 30
    bm25_k: int = 30
    fused_k: int = 20
    final_k: int = 6
    context_tokens: int = 3000
    reranker: Literal["minilm", "none"] = "minilm"
    rerank_max_candidates: int = 20
    timeout_seconds: float = 10.0
    rrf_k: int | None = None
    rrf_weights: tuple[float, float] | None = None

    def validate(self) -> None:
        if (
            min(
                self.dense_k,
                self.bm25_k,
                self.fused_k,
                self.final_k,
                self.context_tokens,
                self.rerank_max_candidates,
            )
            < 1
            or self.timeout_seconds <= 0
        ):
            raise ValueError("Retrieval limits must be positive.")
        if self.rrf_k is not None and self.rrf_k <= 0:
            raise ValueError("RRF_K must be positive when set.")
        if self.rrf_weights is not None and (
            len(self.rrf_weights) != 2 or any(weight <= 0 for weight in self.rrf_weights)
        ):
            raise ValueError("RRF weights must contain two positive values.")


@dataclass(frozen=True)
class RetrievalChunk:
    chunk_id: UUID
    document_id: UUID
    document_title: str
    version_number: int
    page_start: int
    page_end: int
    section_path: list[str]
    text: str
    token_count: int
    dense_rank: int | None = None
    dense_score: float | None = None
    bm25_rank: int | None = None
    bm25_score: float | None = None
    fused_score: float | None = None
    rerank_score: float | None = None


@dataclass(frozen=True)
class RetrievalDiagnostics:
    dense_count: int
    bm25_count: int
    fused_count: int
    hydrated_count: int
    reranked_count: int
    selected_count: int
    timings_seconds: dict[str, float]
    reranker_skipped: bool = False
    degraded: bool = False


@dataclass(frozen=True)
class RetrievalResult:
    chunks: list[RetrievalChunk]
    diagnostics: RetrievalDiagnostics
    model_name: str
    model_revision: str
    collection: str
