from __future__ import annotations

import os
from pathlib import Path

import pytest
from pydantic import SecretStr

from rag_platform.core.config import WorkerSettings
from rag_platform.indexing.embeddings import (
    EmbeddingFailure,
    FakeEmbedder,
    load_embedder,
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
