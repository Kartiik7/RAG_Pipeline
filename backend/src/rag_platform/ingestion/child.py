from __future__ import annotations

import argparse
import importlib
import logging
from importlib.metadata import version
from pathlib import Path
from typing import Any

from docling.datamodel.base_models import InputFormat
from docling.datamodel.pipeline_options import (  # type: ignore[attr-defined]
    AcceleratorOptions,
    PdfPipelineOptions,
)
from docling.document_converter import DocumentConverter, PdfFormatOption
from pydantic import SecretStr
from pypdf import PdfReader

from rag_platform.core.config import WorkerSettings
from rag_platform.ingestion.chunker import create_chunk_records, make_chunker
from rag_platform.ingestion.contracts import ChildError, ChildResult
from rag_platform.ingestion.versions import chunker_version

ERROR_CODES = {
    "encrypted",
    "corrupt_pdf",
    "no_text_layer",
    "too_many_pages",
    "parse_timeout",
    "parse_failed",
    "resource_limit",
    "empty_content",
}


def precheck_pdf(path: Path, page_limit: int) -> tuple[int, str | None]:
    try:
        reader = PdfReader(path, strict=True)
        if reader.is_encrypted:
            return 0, "encrypted"
        page_count = len(reader.pages)
        if page_count > page_limit:
            return page_count, "too_many_pages"
        has_text = any((page.extract_text() or "").strip() for page in reader.pages)
        if not has_text:
            return page_count, "no_text_layer"
        return page_count, None
    except Exception:
        return 0, "corrupt_pdf"


def _parse(path: Path, profile: str, settings: WorkerSettings) -> dict[str, Any]:
    from docling.backend.pypdfium2_backend import PyPdfiumDocumentBackend

    options = PdfPipelineOptions(
        do_ocr=False,
        do_table_structure=profile == "standard",
        do_code_enrichment=False,
        do_formula_enrichment=False,
        do_picture_classification=False,
        generate_page_images=False,
        generate_picture_images=False,
        artifacts_path=settings.docling_artifacts_path,
        accelerator_options=AcceleratorOptions(
            device="cpu", num_threads=settings.ingest_num_threads
        ),
    )
    pdf_options: dict[str, Any] = {"pipeline_options": options}
    if profile == "light":
        pdf_options["backend"] = PyPdfiumDocumentBackend
    converter = DocumentConverter(
        allowed_formats=[InputFormat.PDF],
        format_options={InputFormat.PDF: PdfFormatOption(**pdf_options)},
        show_progress=False,
    )
    converted = converter.convert(path, raises_on_error=True)
    document = converted.document
    page_count = len(document.pages)
    chunker = make_chunker(settings)
    chunks = create_chunk_records(document, chunker, page_count=page_count)
    if not chunks:
        raise _FixedError("empty_content")
    return {
        "page_count": page_count,
        "parser_name": "docling",
        "parser_version": version("docling"),
        "parser_profile": profile,
        "chunker_version": chunker_version(),
        "tokenizer_name": settings.chunk_tokenizer,
        "tokenizer_revision": settings.chunk_tokenizer_revision,
        "chunk_max_tokens": settings.chunk_max_tokens,
        "chunks": chunks,
    }


class _FixedError(Exception):
    def __init__(self, code: str) -> None:
        self.code = code if code in ERROR_CODES else "parse_failed"


def _peak_memory_bytes() -> int | None:
    try:
        psutil = importlib.import_module("psutil")

        memory = psutil.Process().memory_info()
        return int(getattr(memory, "peak_wset", memory.rss))
    except Exception:
        return None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("input_path")
    parser.add_argument("output_path")
    parser.add_argument("profile", choices=("standard", "light"))
    arguments = parser.parse_args(argv)
    logging.disable(logging.CRITICAL)
    try:
        settings = WorkerSettings(
            worker_database_url=(
                SecretStr("postgresql+psycopg://placeholder:placeholder@127.0.0.1/placeholder")
            )
        )
        input_path = Path(arguments.input_path)
        page_count, precheck_error = precheck_pdf(input_path, settings.ingest_max_pages)
        if precheck_error:
            result: ChildError | ChildResult = ChildError(error_code=precheck_error)
        else:
            payload = _parse(input_path, arguments.profile, settings)
            if payload["page_count"] != page_count:
                raise _FixedError("parse_failed")
            payload["peak_memory_bytes"] = _peak_memory_bytes()
            result = ChildResult.model_validate(payload)
    except _FixedError as exc:
        result = ChildError(error_code=exc.code)
    except MemoryError:
        result = ChildError(error_code="resource_limit")
    except Exception:
        result = ChildError(error_code="parse_failed")
    output_path = Path(arguments.output_path)
    output_path.write_text(result.model_dump_json(), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
