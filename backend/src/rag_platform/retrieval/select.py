from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import replace

from rag_platform.retrieval.types import RetrievalChunk


def select_context(
    chunks: list[RetrievalChunk],
    *,
    token_budget: int,
    max_chunks: int,
    count_tokens: Callable[[str], int] | None = None,
    truncate_text: Callable[[str, int], tuple[str, int]] | None = None,
) -> list[RetrievalChunk]:
    selected: list[RetrievalChunk] = []
    seen_terms: list[set[str]] = []
    total_tokens = 0
    for chunk in chunks:
        terms = set(re.findall(r"\w+", chunk.text.casefold()))
        if terms and any(_jaccard(terms, prior) >= 0.9 for prior in seen_terms):
            continue
        chunk_tokens = count_tokens(chunk.text) if count_tokens else chunk.token_count
        remaining = token_budget - total_tokens
        if chunk_tokens > remaining:
            if selected or truncate_text is None:
                continue
            truncated, chunk_tokens = truncate_text(chunk.text, token_budget)
            chunk = replace(chunk, text=truncated, token_count=chunk_tokens)
            terms = set(re.findall(r"\w+", chunk.text.casefold()))
        if total_tokens + chunk_tokens > token_budget:
            continue
        selected.append(chunk)
        seen_terms.append(terms)
        total_tokens += chunk_tokens
        if len(selected) >= max_chunks:
            break
    if not selected and chunks:
        selected.append(chunks[0])
    return selected


def _jaccard(left: set[str], right: set[str]) -> float:
    union = left | right
    return len(left & right) / len(union) if union else 1.0
