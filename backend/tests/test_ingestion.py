from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path
from uuid import uuid4

import pytest
from pydantic import SecretStr
from pypdf import PdfReader, PdfWriter
from reportlab.lib import colors  # type: ignore[import-untyped]
from reportlab.lib.pagesizes import letter  # type: ignore[import-untyped]
from reportlab.pdfgen.canvas import Canvas  # type: ignore[import-untyped]
from reportlab.platypus import SimpleDocTemplate, Table, TableStyle  # type: ignore[import-untyped]

from rag_platform.core.config import WorkerSettings
from rag_platform.ingestion.child import precheck_pdf
from rag_platform.ingestion.chunker import _remove_repeated_margin_lines
from rag_platform.ingestion.contracts import ChildResult, IngestPayload
from rag_platform.ingestion.runner import _child_environment, run_child

pytestmark = pytest.mark.ingest


def test_ingest_job_accepts_json_uuid_identifiers() -> None:
    payload = IngestPayload.model_validate(
        {"document_id": str(uuid4()), "version_id": str(uuid4())}
    )
    assert payload.document_id.int != 0


def test_repeated_margin_cleanup_removes_only_exact_lines() -> None:
    text = "Confidential report\nThe word report remains in body text.\nA page footer"
    cleaned = _remove_repeated_margin_lines(text, {"Confidential report", "A page footer"})
    assert cleaned == "The word report remains in body text."


def _settings() -> WorkerSettings:
    return WorkerSettings(
        worker_database_url=SecretStr("postgresql+psycopg://not-used:not-used@127.0.0.1/unused"),
        chunk_tokenizer_path="C:/models/tokenizer",
        docling_artifacts_path="C:/models/docling",
    )


def test_child_environment_does_not_inherit_database_or_cloud_credentials(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DATABASE_URL", "not-inherited")
    monkeypatch.setenv("WORKER_DATABASE_URL", "not-inherited")
    monkeypatch.setenv("OCI_S3_SECRET_KEY", "not-inherited")
    environment = _child_environment(_settings(), tmp_path, 100)

    assert "DATABASE_URL" not in environment
    assert "WORKER_DATABASE_URL" not in environment
    assert "OCI_S3_SECRET_KEY" not in environment
    assert str(Path(sys.executable).resolve().parent) in environment["PATH"].split(os.pathsep)
    assert environment["HOME"] == str(tmp_path)
    assert environment["USERPROFILE"] == str(tmp_path)
    assert environment["HF_HUB_OFFLINE"] == "1"
    assert environment["TRANSFORMERS_OFFLINE"] == "1"
    assert environment["INGEST_MAX_PAGES"] == "100"
    if sys.platform == "win32":
        assert environment["USERNAME"] == "rag-worker"


def test_precheck_rejects_encrypted_and_corrupt_documents(tmp_path: Path) -> None:
    source = tmp_path / "source.pdf"
    canvas = Canvas(str(source))
    canvas.drawString(72, 720, "Private parser test content")
    canvas.save()
    encrypted = tmp_path / "encrypted.pdf"
    writer = PdfWriter()
    writer.append_pages_from_reader(PdfReader(source))
    writer.encrypt("test-password")
    with encrypted.open("wb") as stream:
        writer.write(stream)
    corrupt = tmp_path / "corrupt.pdf"
    corrupt.write_bytes(b"not a valid pdf")

    assert precheck_pdf(encrypted, 100)[1] == "encrypted"
    assert precheck_pdf(corrupt, 100)[1] == "corrupt_pdf"


def test_precheck_enforces_page_limit_and_text_pdf_support(tmp_path: Path) -> None:
    over_limit = tmp_path / "many-pages.pdf"
    canvas = Canvas(str(over_limit))
    for page in range(31):
        canvas.drawString(72, 720, f"Page {page + 1} text")
        canvas.showPage()
    canvas.save()

    assert precheck_pdf(over_limit, 30)[1] == "too_many_pages"
    page_count, error = precheck_pdf(over_limit, 100)
    assert page_count > 0
    assert error is None


def _run_real_docling(path: Path) -> ChildResult:
    models = Path(__file__).resolve().parents[1] / ".venv" / ".phase7-models"
    if not (models / "docling").is_dir() or not (models / "tokenizer").is_dir():
        pytest.skip("Pinned local Docling and tokenizer artifacts are unavailable.")
    settings = WorkerSettings(
        worker_database_url=SecretStr("postgresql+psycopg://not-used:not-used@127.0.0.1/unused"),
        ingest_num_threads=2,
        ingest_parse_timeout_seconds=300,
        chunk_max_tokens=400,
        chunk_tokenizer_path=str(models / "tokenizer"),
        docling_artifacts_path=str(models / "docling"),
    )
    return asyncio.run(run_child(path, profile="standard", page_limit=100, settings=settings))


def test_real_docling_page_accuracy(tmp_path: Path) -> None:
    pdf_path = tmp_path / "page-accuracy.pdf"
    canvas = Canvas(str(pdf_path), pagesize=letter)
    for page in range(3):
        canvas.drawString(72, 720, f"Body text for page {page + 1}.")
        canvas.showPage()
    canvas.save()

    result = _run_real_docling(pdf_path)
    assert result.page_count == len(PdfReader(pdf_path).pages) == 3
    assert all(
        1 <= chunk.page_start <= chunk.page_end <= result.page_count for chunk in result.chunks
    )


def test_real_docling_repeats_table_headers(tmp_path: Path) -> None:
    pdf_path = tmp_path / "table-header.pdf"
    rows = [["Metric Name", "Value Count"]]
    rows.extend([[f"Metric {index:03d}", str(index)] for index in range(180)])
    table = Table(rows, colWidths=(220, 120), repeatRows=1)
    table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colors.lightgrey),
                ("GRID", (0, 0), (-1, -1), 0.25, colors.grey),
                ("FONTSIZE", (0, 0), (-1, -1), 8),
            ]
        )
    )
    SimpleDocTemplate(str(pdf_path), pagesize=letter).build([table])

    result = _run_real_docling(pdf_path)
    table_chunks = [chunk.text.casefold() for chunk in result.chunks if chunk.kind == "table"]
    assert result.page_count >= 2
    assert len(table_chunks) >= 2
    assert all("metric name" in text and "value count" in text for text in table_chunks)


def test_real_docling_excludes_repeated_headers_and_footers(tmp_path: Path) -> None:
    pdf_path = tmp_path / "header-footer.pdf"
    canvas = Canvas(str(pdf_path), pagesize=letter)
    for page in range(3):
        canvas.drawString(72, 770, "Repeated Benchmark Header")
        canvas.drawString(72, 400, f"Unique body text on page {page + 1}.")
        canvas.drawString(72, 35, "Repeated Benchmark Footer")
        canvas.showPage()
    canvas.save()

    result = _run_real_docling(pdf_path)
    text = "\n".join(chunk.text.casefold() for chunk in result.chunks)
    assert result.page_count == 3
    assert "unique body text" in text
    assert "repeated benchmark header" not in text
    assert "repeated benchmark footer" not in text
