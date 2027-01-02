from __future__ import annotations

import math
import os
import subprocess
import sys
from pathlib import Path
from uuid import uuid4

import pytest
from tokenizers import Tokenizer, models, pre_tokenizers

from rag_platform.core.config import Settings
from rag_platform.indexing.embeddings import MODEL_CATALOG, load_embedder
from rag_platform.retrieval.query import InvalidQuery, normalize_query
from rag_platform.retrieval.rerank import MiniLMReranker, truncate_pair
from rag_platform.retrieval.select import select_context
from rag_platform.retrieval.types import RetrievalChunk, RetrievalOptions


def _chunk(text: str, tokens: int) -> RetrievalChunk:
    return RetrievalChunk(
        chunk_id=uuid4(),
        document_id=uuid4(),
        document_title="safe test title",
        version_number=1,
        page_start=1,
        page_end=1,
        section_path=[],
        text=text,
        token_count=tokens,
    )


@pytest.mark.unit
def test_query_normalization_and_limits() -> None:
    assert normalize_query("Ａ  policy\nquestion ", 100) == "A policy question"
    with pytest.raises(InvalidQuery) as invalid:
        normalize_query(" \t\n", 100)
    assert str(invalid.value) == "invalid_query"
    with pytest.raises(InvalidQuery):
        normalize_query("too long", 7)


@pytest.mark.unit
def test_context_selection_deduplicates_and_respects_budget() -> None:
    first = _chunk("The leave policy allows twenty paid days each year.", 5)
    duplicate = _chunk("The leave policy allows twenty paid days each year.", 5)
    other = _chunk("Invoices use a separate approval path.", 4)
    selected = select_context([first, duplicate, other], token_budget=9, max_chunks=6)
    assert [chunk.chunk_id for chunk in selected] == [first.chunk_id, other.chunk_id]
    assert select_context([_chunk("oversize", 50)], token_budget=1, max_chunks=1)


@pytest.mark.unit
def test_retrieval_options_validate_ablation_settings() -> None:
    RetrievalOptions(mode="dense", reranker="none", rrf_k=3, rrf_weights=(2.0, 1.0)).validate()
    with pytest.raises(ValueError):
        RetrievalOptions(dense_k=0).validate()
    with pytest.raises(ValueError):
        RetrievalOptions(rrf_weights=(1.0, 0.0)).validate()


@pytest.mark.unit
def test_registered_embedding_models_have_explicit_query_conventions() -> None:
    assert set(MODEL_CATALOG) == {
        "BAAI/bge-small-en-v1.5",
        "sentence-transformers/all-MiniLM-L6-v2",
    }
    assert all(spec.query_method == "query_embed" for spec in MODEL_CATALOG.values())
    assert all(spec.query_instruction == "" for spec in MODEL_CATALOG.values())


@pytest.mark.embed
def test_real_query_embedding_ranks_its_paraphrased_source_first() -> None:
    embedder = load_embedder(Settings(environment="test"))
    passages = [
        "Full-time staff receive eighteen paid vacation days each calendar year.",
        "Invoices require approval from the finance team before payment.",
        "The office is closed on public holidays and weekends.",
    ]
    query = "How many paid days off does a full-time employee receive annually?"
    vectors = embedder.embed(passages).vectors
    query_vector = embedder.embed_query(query).vectors[0]
    scores = [
        sum(left * right for left, right in zip(query_vector, vector, strict=True))
        / (
            math.sqrt(sum(value * value for value in query_vector))
            * math.sqrt(sum(value * value for value in vector))
        )
        for vector in vectors
    ]
    assert max(range(len(scores)), key=scores.__getitem__) == 0


@pytest.mark.unit
def test_reranker_pair_truncation_is_bounded() -> None:
    tokenizer = Tokenizer(
        models.WordLevel(
            vocab={"[UNK]": 0, "[CLS]": 1, "[SEP]": 2, "q": 3, "a": 4, "b": 5},
            unk_token="[UNK]",
        )
    )
    tokenizer.pre_tokenizer = pre_tokenizers.Whitespace()
    query, document = truncate_pair(tokenizer, "q q", "a a a a a a", token_limit=5)
    assert len(tokenizer.encode(query, document).ids) <= 5
    assert len(tokenizer.encode(document).ids) < 6


@pytest.mark.rerank
def test_real_minilm_reranks_relevant_chunk_first() -> None:
    reranker = MiniLMReranker(Path(".data/models/reranker"), threads=2)
    query = "How can I reset my account password?"
    relevant = _chunk(
        "Use the password reset link on the sign-in page to choose a new password.", 14
    )
    unrelated = _chunk("The greenhouse irrigation schedule changes during winter months.", 8)
    scores = reranker.rerank(query, [unrelated, relevant])
    assert scores[1] > scores[0]


@pytest.mark.unit
def test_retrieval_and_api_import_without_worker_only_packages() -> None:
    backend_root = Path(__file__).resolve().parents[1]
    script = """
import importlib.abc
import sys
blocked = ('docling', 'docling_core', 'torch', 'torchvision', 'transformers', 'onnxruntime')
class BlockHeavy(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        del path, target
        if any(fullname == name or fullname.startswith(name + '.') for name in blocked):
            raise AssertionError('blocked worker package: ' + fullname)
        return None
sys.meta_path.insert(0, BlockHeavy())
import rag_platform.retrieval
import rag_platform.main
import rag_platform.documents.worker
import rag_platform.ingestion.worker
import rag_platform.jobs.registry
"""
    environment = os.environ.copy()
    environment["PYTHONPATH"] = str(backend_root / "src")
    completed = subprocess.run(
        [sys.executable, "-c", script],
        cwd=backend_root,
        env=environment,
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
