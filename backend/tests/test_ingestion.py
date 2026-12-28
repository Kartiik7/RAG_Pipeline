from __future__ import annotations

from pathlib import Path
from uuid import uuid4

import pytest
from pydantic import SecretStr
from pypdf import PdfReader, PdfWriter
from reportlab.pdfgen.canvas import Canvas  # type: ignore[import-untyped]

from rag_platform.core.config import WorkerSettings
from rag_platform.ingestion.child import precheck_pdf
from rag_platform.ingestion.chunker import _remove_repeated_margin_lines
from rag_platform.ingestion.contracts import IngestPayload
from rag_platform.ingestion.runner import _child_environment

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
    assert environment["HOME"] == str(tmp_path)
    assert environment["USERPROFILE"] == str(tmp_path)
    assert environment["HF_HUB_OFFLINE"] == "1"
    assert environment["TRANSFORMERS_OFFLINE"] == "1"
    assert environment["INGEST_MAX_PAGES"] == "100"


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
