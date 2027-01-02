"""Bake and verify the pinned offline cross-encoder model."""

from __future__ import annotations

import json
import shutil
import sys
import tempfile
from pathlib import Path
from uuid import uuid4

from huggingface_hub import snapshot_download

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from rag_platform.indexing.embeddings import file_sha256
from rag_platform.retrieval.rerank import (
    RERANKER_FILES,
    RERANKER_LICENSE,
    RERANKER_NAME,
    RERANKER_REPOSITORY,
    RERANKER_REVISION,
    MiniLMReranker,
)
from rag_platform.retrieval.types import RetrievalChunk


def download_reranker(model_path: Path) -> None:
    model_path.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="rag-reranker-model-") as cache_dir:
        snapshot = Path(
            snapshot_download(
                repo_id=RERANKER_REPOSITORY,
                revision=RERANKER_REVISION,
                cache_dir=cache_dir,
                allow_patterns=list(RERANKER_FILES),
            )
        )
        hashes: dict[str, str] = {}
        for filename in RERANKER_FILES:
            source = snapshot / filename
            if not source.is_file():
                raise ValueError(f"Pinned reranker snapshot is missing {filename}.")
            destination = model_path / filename
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, destination)
            hashes[filename] = file_sha256(destination)
    manifest = {
        "model_name": RERANKER_NAME,
        "repository": RERANKER_REPOSITORY,
        "revision": RERANKER_REVISION,
        "license": RERANKER_LICENSE,
        "files": hashes,
    }
    (model_path / "manifest.json").write_text(
        json.dumps(manifest, sort_keys=True, separators=(",", ":")), encoding="utf-8"
    )
    model = MiniLMReranker(model_path, threads=2)
    sample = RetrievalChunk(
        chunk_id=uuid4(),
        document_id=uuid4(),
        document_title="",
        version_number=1,
        page_start=1,
        page_end=1,
        section_path=[],
        text="offline model verification text",
        token_count=4,
    )
    scores = model.rerank("offline model verification", [sample])
    if len(scores) != 1:
        raise ValueError("Pinned reranker failed its offline verification.")


if __name__ == "__main__":
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("/opt/models/reranker")
    download_reranker(target)
    print("reranker_model_artifacts_verified")
