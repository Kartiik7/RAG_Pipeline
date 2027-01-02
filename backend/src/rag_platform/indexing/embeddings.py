from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any, Protocol, cast

MODEL_REVISION = "aa8f8b060edb00e03bfdd08813a2949946c8ba55"
MODEL_REPOSITORY = "Qdrant/bge-small-en-v1.5-onnx-Q"
MODEL_FILES = (
    "config.json",
    "model_optimized.onnx",
    "ort_config.json",
    "special_tokens_map.json",
    "tokenizer.json",
    "tokenizer_config.json",
    "vocab.txt",
)


@dataclass(frozen=True)
class ModelSpec:
    name: str
    repository: str
    revision: str
    dimension: int
    token_limit: int
    license: str
    files: tuple[str, ...]
    query_instruction: str = ""
    artifact_subdir: str = ""
    query_method: str = "query_embed"


MODEL_CATALOG: dict[str, ModelSpec] = {
    "BAAI/bge-small-en-v1.5": ModelSpec(
        name="BAAI/bge-small-en-v1.5",
        repository=MODEL_REPOSITORY,
        revision=MODEL_REVISION,
        dimension=384,
        token_limit=512,
        license="MIT",
        files=MODEL_FILES,
        query_instruction="",
    ),
    "sentence-transformers/all-MiniLM-L6-v2": ModelSpec(
        name="sentence-transformers/all-MiniLM-L6-v2",
        repository="Qdrant/all-MiniLM-L6-v2-onnx",
        revision="d13954661f83248295ba75c1ed411eef3b7b936e",
        dimension=384,
        token_limit=256,
        license="Apache-2.0",
        files=(
            "config.json",
            "model.onnx",
            "special_tokens_map.json",
            "tokenizer.json",
            "tokenizer_config.json",
            "vocab.txt",
        ),
        query_instruction="",
        artifact_subdir="all-minilm-l6-v2",
    ),
}


@dataclass(frozen=True)
class EmbeddingResult:
    vectors: list[list[float]]
    model_name: str
    revision: str
    dimension: int


class EmbeddingFailure(RuntimeError):
    """A fixed-code embedding error that never includes input text or model output."""

    code = "embedding_failed"

    def __init__(self) -> None:
        super().__init__(self.code)


class Embedder(Protocol):
    @property
    def model_name(self) -> str: ...

    @property
    def revision(self) -> str: ...

    @property
    def dimension(self) -> int: ...

    def embed(self, texts: list[str]) -> EmbeddingResult: ...

    def embed_query(self, query: str) -> EmbeddingResult: ...


class EmbeddingSettings(Protocol):
    embedding_model: str
    embedding_model_path: str
    embedding_threads: int
    embedding_batch_size: int


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def verify_model_manifest(model_name: str, model_path: Path) -> tuple[ModelSpec, str]:
    spec = MODEL_CATALOG.get(model_name)
    if spec is None:
        raise EmbeddingFailure()
    try:
        manifest = json.loads((model_path / "manifest.json").read_text(encoding="utf-8"))
        if (
            not isinstance(manifest, dict)
            or manifest.get("model_name") != spec.name
            or manifest.get("repository") != spec.repository
            or manifest.get("revision") != spec.revision
            or manifest.get("dimension") != spec.dimension
            or manifest.get("token_limit") != spec.token_limit
            or manifest.get("license") != spec.license
            or manifest.get("query_instruction") != spec.query_instruction
            or manifest.get("query_method") != spec.query_method
            or not isinstance(manifest.get("files"), dict)
            or set(manifest["files"]) != set(spec.files)
        ):
            raise EmbeddingFailure()
        for filename in spec.files:
            candidate = model_path / filename
            if not candidate.is_file() or file_sha256(candidate) != manifest["files"][filename]:
                raise EmbeddingFailure()
    except (OSError, UnicodeError, json.JSONDecodeError, TypeError, KeyError):
        raise EmbeddingFailure() from None
    return spec, cast(str, manifest["revision"])


class FastEmbedder:
    def __init__(
        self,
        *,
        model_name: str,
        model_path: Path,
        threads: int,
        batch_size: int,
    ) -> None:
        spec, revision = verify_model_manifest(model_name, model_path)
        try:
            from fastembed import TextEmbedding
            from tokenizers import Tokenizer

            self._model = TextEmbedding(
                model_name=spec.name,
                cache_dir=str(model_path.parent),
                threads=threads,
                cuda=False,
                specific_model_path=str(model_path),
                local_files_only=True,
            )
            self._tokenizer = Tokenizer.from_file(str(model_path / "tokenizer.json"))
            self._tokenizer.no_truncation()
            if self._model.embedding_size != spec.dimension:
                raise EmbeddingFailure()
        except EmbeddingFailure:
            raise
        except Exception:
            raise EmbeddingFailure() from None
        self._spec = spec
        self._revision = revision
        self._batch_size = batch_size

    @property
    def model_name(self) -> str:
        return self._spec.name

    @property
    def revision(self) -> str:
        return self._revision

    @property
    def dimension(self) -> int:
        return self._spec.dimension

    def embed(self, texts: list[str]) -> EmbeddingResult:
        return self._embed(texts, query=False)

    def embed_query(self, query: str) -> EmbeddingResult:
        return self._embed([self._spec.query_instruction + query], query=True)

    def count_tokens(self, text: str) -> int:
        return len(self._tokenizer.encode(text).ids)

    def truncate_text(self, text: str, token_limit: int) -> tuple[str, int]:
        if token_limit < 1:
            raise ValueError("Token limit must be positive.")
        ids = self._tokenizer.encode(text).ids[:token_limit]
        truncated = self._tokenizer.decode(ids)
        return truncated, len(self._tokenizer.encode(truncated).ids)

    def _embed(self, texts: list[str], *, query: bool) -> EmbeddingResult:
        if any(not text.strip() for text in texts):
            raise EmbeddingFailure()
        try:
            if any(
                len(self._tokenizer.encode(text).ids) > self._spec.token_limit for text in texts
            ):
                raise EmbeddingFailure()
            embed = self._model.query_embed if query else self._model.passage_embed
            vectors = [
                [float(value) for value in vector]
                for vector in embed(texts, batch_size=self._batch_size, parallel=None)
            ]
        except EmbeddingFailure:
            raise
        except Exception:
            raise EmbeddingFailure() from None
        if len(vectors) != len(texts) or any(
            len(vector) != self.dimension or any(not math.isfinite(value) for value in vector)
            for vector in vectors
        ):
            raise EmbeddingFailure()
        return EmbeddingResult(vectors, self.model_name, self.revision, self.dimension)


@lru_cache(maxsize=4)
def _load_embedder(model_name: str, model_path: str, threads: int, batch_size: int) -> FastEmbedder:
    return FastEmbedder(
        model_name=model_name,
        model_path=Path(model_path),
        threads=threads,
        batch_size=batch_size,
    )


def load_embedder(settings: EmbeddingSettings) -> FastEmbedder:
    spec = MODEL_CATALOG.get(settings.embedding_model)
    if spec is None:
        raise EmbeddingFailure()
    model_path = Path(settings.embedding_model_path)
    if spec.artifact_subdir:
        model_path /= spec.artifact_subdir
    return _load_embedder(
        settings.embedding_model,
        str(model_path),
        settings.embedding_threads,
        settings.embedding_batch_size,
    )


class FakeEmbedder:
    """Small deterministic embedder for index and publication tests."""

    def __init__(self, dimension: int = 8, token_limit: int = 512) -> None:
        if dimension <= 0 or token_limit <= 0:
            raise ValueError("Fake embedding dimensions and token limit must be positive.")
        self._dimension = dimension
        self._token_limit = token_limit

    @property
    def model_name(self) -> str:
        return "fake/test"

    @property
    def revision(self) -> str:
        return "sha256-v1"

    @property
    def dimension(self) -> int:
        return self._dimension

    def embed(self, texts: list[str]) -> EmbeddingResult:
        if any(not text.strip() or len(text.split()) > self._token_limit for text in texts):
            raise EmbeddingFailure()
        vectors: list[list[float]] = []
        for text in texts:
            digest = hashlib.sha256(text.encode("utf-8")).digest()
            values = [
                (digest[index % len(digest)] - 127.5) / 127.5 for index in range(self.dimension)
            ]
            norm = math.sqrt(sum(value * value for value in values)) or 1.0
            vectors.append([value / norm for value in values])
        return EmbeddingResult(vectors, self.model_name, self.revision, self.dimension)

    def embed_query(self, query: str) -> EmbeddingResult:
        return self.embed([query])

    def count_tokens(self, text: str) -> int:
        return len(text.split())

    def truncate_text(self, text: str, token_limit: int) -> tuple[str, int]:
        words = text.split()[:token_limit]
        return " ".join(words), len(words)


def _manifest_payload(spec: ModelSpec, hashes: dict[str, str]) -> dict[str, Any]:
    return {
        "model_name": spec.name,
        "repository": spec.repository,
        "revision": spec.revision,
        "dimension": spec.dimension,
        "token_limit": spec.token_limit,
        "license": spec.license,
        "query_instruction": spec.query_instruction,
        "query_method": spec.query_method,
        "files": hashes,
    }
