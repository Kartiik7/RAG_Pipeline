"""Bake the minimal offline parser and tokenizer artifacts into the worker image."""

import os
import sys
from pathlib import Path

from docling.utils.model_downloader import download_models
from download_embedding_model import download_embedding_model
from transformers import AutoTokenizer

from rag_platform.indexing.embeddings import MODEL_CATALOG

TOKENIZER = "BAAI/bge-small-en-v1.5"
TOKENIZER_REVISION = "5c38ec7c405ec4b44b94cc5a9bb96e735b38267a"  # gitleaks:allow


def main() -> None:
    root = Path(sys.argv[1]) if len(sys.argv) == 2 else Path("/opt/models")
    download_models(
        root / "docling",
        with_layout=True,
        with_tableformer=True,
        with_tableformer_v2=False,
        with_code_formula=False,
        with_picture_classifier=False,
        with_smolvlm=False,
        with_granitedocling=False,
        with_smoldocling=False,
        with_granite_vision=False,
        with_rapidocr=False,
        with_easyocr=False,
        with_nemotron_ocr=False,
    )
    tokenizer_path = root / "tokenizer"
    tokenizer = AutoTokenizer.from_pretrained(TOKENIZER, revision=TOKENIZER_REVISION)
    tokenizer.save_pretrained(tokenizer_path)
    model_name = os.environ.get("EMBEDDING_MODEL", "BAAI/bge-small-en-v1.5")
    spec = MODEL_CATALOG.get(model_name)
    if spec is None:
        raise ValueError("The configured embedding model has no pinned offline artifact.")
    download_embedding_model(root / "embedding", model_name)


if __name__ == "__main__":
    main()
