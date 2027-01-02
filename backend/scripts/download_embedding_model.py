"""Bake and verify a pinned FastEmbed model snapshot for offline worker use."""

from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

from huggingface_hub import snapshot_download

# Direct script execution puts `backend/scripts` on sys.path, not `backend/src`.
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from rag_platform.indexing.embeddings import (
    MODEL_CATALOG,
    FastEmbedder,
    _manifest_payload,
    file_sha256,
)


def download_embedding_model(model_path: Path, model_name: str) -> None:
    spec = MODEL_CATALOG.get(model_name)
    if spec is None:
        raise ValueError("The configured embedding model has no pinned offline artifact.")
    if spec.artifact_subdir:
        model_path /= spec.artifact_subdir
    model_path.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="rag-embedding-model-") as cache_dir:
        snapshot = Path(
            snapshot_download(
                repo_id=spec.repository,
                revision=spec.revision,
                cache_dir=cache_dir,
                allow_patterns=list(spec.files),
            )
        )
        hashes: dict[str, str] = {}
        for filename in spec.files:
            source = snapshot / filename
            if not source.is_file():
                raise ValueError("Pinned embedding model snapshot is incomplete.")
            destination = model_path / filename
            shutil.copyfile(source, destination)
            hashes[filename] = file_sha256(destination)

    manifest = _manifest_payload(spec, hashes)
    (model_path / "manifest.json").write_text(
        json.dumps(manifest, sort_keys=True, separators=(",", ":")),
        encoding="utf-8",
    )
    model = FastEmbedder(
        model_name=model_name,
        model_path=model_path,
        threads=2,
        batch_size=2,
    )
    result = model.embed(["Offline embedding artifact verification."])
    if result.dimension != spec.dimension or len(result.vectors) != 1:
        raise ValueError("Pinned embedding model failed the offline verification.")


def main() -> None:
    model_path = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("/opt/models/embedding")
    model_name = os.environ.get("EMBEDDING_MODEL", "BAAI/bge-small-en-v1.5")
    download_embedding_model(model_path, model_name)
    print("embedding_model_artifacts_verified")


if __name__ == "__main__":
    main()
