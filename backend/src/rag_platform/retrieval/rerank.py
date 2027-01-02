from __future__ import annotations

import threading
from pathlib import Path
from typing import Any

from tokenizers import Tokenizer

from rag_platform.indexing.embeddings import file_sha256
from rag_platform.retrieval.types import RetrievalChunk

RERANKER_NAME = "Xenova/ms-marco-MiniLM-L-6-v2"
RERANKER_REPOSITORY = "Xenova/ms-marco-MiniLM-L-6-v2"
RERANKER_REVISION = "e746e4abf0750f080e1e996a20dfcb32482661f2"
RERANKER_LICENSE = "Apache-2.0"
RERANKER_TOKEN_LIMIT = 512
RERANKER_FILES = (
    "config.json",
    "onnx/model.onnx",
    "special_tokens_map.json",
    "tokenizer.json",
    "tokenizer_config.json",
    "vocab.txt",
)


class RerankerUnavailable(RuntimeError):
    code = "reranker_unavailable"


def verify_reranker_model(model_path: Path) -> None:
    import json

    try:
        manifest = json.loads((model_path / "manifest.json").read_text(encoding="utf-8"))
        if (
            not isinstance(manifest, dict)
            or manifest.get("model_name") != RERANKER_NAME
            or manifest.get("repository") != RERANKER_REPOSITORY
            or manifest.get("revision") != RERANKER_REVISION
            or manifest.get("license") != RERANKER_LICENSE
            or manifest.get("files") is None
            or set(manifest["files"]) != set(RERANKER_FILES)
        ):
            raise RerankerUnavailable()
        for filename in RERANKER_FILES:
            file_path = model_path / filename
            if not file_path.is_file() or file_sha256(file_path) != manifest["files"][filename]:
                raise RerankerUnavailable()
    except RerankerUnavailable:
        raise
    except (OSError, UnicodeError, ValueError, TypeError, KeyError):
        raise RerankerUnavailable() from None


def truncate_pair(
    tokenizer: Tokenizer, query: str, document: str, *, token_limit: int = RERANKER_TOKEN_LIMIT
) -> tuple[str, str]:
    if token_limit < 4:
        raise ValueError("Reranker token limit is too small.")
    query_ids = tokenizer.encode(query).ids[: token_limit - 4]
    bounded_query = tokenizer.decode(query_ids)
    document_ids = tokenizer.encode(document).ids
    overhead = len(tokenizer.encode(bounded_query, document).ids) - len(document_ids)
    max_document = max(0, token_limit - overhead)
    bounded_document = tokenizer.decode(document_ids[:max_document])
    while len(tokenizer.encode(bounded_query, bounded_document).ids) > token_limit:
        max_document -= 1
        bounded_document = tokenizer.decode(document_ids[: max(0, max_document)])
    return bounded_query, bounded_document


class MiniLMReranker:
    def __init__(self, model_path: Path, *, threads: int = 2) -> None:
        verify_reranker_model(model_path)
        self._path = model_path
        self._threads = threads
        self._lock = threading.Lock()
        self._model: Any = None
        self._tokenizer: Tokenizer | None = None

    def _load(self) -> tuple[Any, Tokenizer]:
        if self._model is None or self._tokenizer is None:
            with self._lock:
                if self._model is None or self._tokenizer is None:
                    from fastembed.rerank.cross_encoder import TextCrossEncoder

                    self._model = TextCrossEncoder(
                        model_name=RERANKER_NAME,
                        cache_dir=str(self._path.parent),
                        specific_model_path=str(self._path),
                        local_files_only=True,
                        threads=self._threads,
                        cuda=False,
                    )
                    self._tokenizer = Tokenizer.from_file(str(self._path / "tokenizer.json"))
        return self._model, self._tokenizer

    def rerank(self, query: str, chunks: list[RetrievalChunk]) -> list[float]:
        model, tokenizer = self._load()
        pairs = [truncate_pair(tokenizer, query, chunk.text) for chunk in chunks]
        scores = [float(score) for score in model.rerank_pairs(pairs, batch_size=8, parallel=None)]
        if len(scores) != len(chunks):
            raise RerankerUnavailable()
        return scores
