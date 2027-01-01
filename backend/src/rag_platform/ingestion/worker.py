from __future__ import annotations

import json
import logging
import time
from importlib.metadata import version
from typing import TYPE_CHECKING, cast

from sqlalchemy.exc import DBAPIError, IntegrityError

from rag_platform.core.config import WorkerSettings
from rag_platform.ingestion.contracts import IngestPayload
from rag_platform.ingestion.runner import IngestionFailure, copy_and_run
from rag_platform.ingestion.versions import chunker_version
from rag_platform.jobs.registry import (
    JobContext,
    JobDefinition,
    JobHandler,
    JobRegistry,
    PermanentJobError,
    TransientJobError,
)
from rag_platform.storage.base import BlobStore

if TYPE_CHECKING:
    from qdrant_client import QdrantClient

logger = logging.getLogger("rag_platform.ingestion")
PARSER_NAME = "docling"
JOB_TIMEOUT_SECONDS = 420
MAX_ATTEMPTS = 3


def register_ingestion_job(
    registry: JobRegistry,
    store: BlobStore,
    settings: WorkerSettings,
    qdrant_client: QdrantClient | None = None,
) -> None:
    index_client = qdrant_client

    async def ingest_once(context: JobContext, payload: IngestPayload) -> None:
        nonlocal index_client
        async with context.tenant_transaction() as connection:
            row = (
                (
                    await connection.execute(
                        """SELECT v.id,v.document_id,v.size_bytes,v.sha256,v.storage_key,v.status,
                              v.parser_name,v.parser_version,v.chunker_version,d.deleted_at,w.kind
                       FROM document_versions v
                       JOIN documents d ON d.id=v.document_id
                       JOIN workspaces w ON w.id=v.tenant_id
                       WHERE v.id=:version AND v.document_id=:document
                       FOR UPDATE OF v,d""",
                        {"version": payload.version_id, "document": payload.document_id},
                    )
                )
                .mappings()
                .one_or_none()
            )
            if row is None or row["deleted_at"] is not None:
                return
            current_chunker = chunker_version()
            parser_version = version("docling")
            already_chunked = (
                row["status"] == "chunked"
                and row["parser_name"] == PARSER_NAME
                and row["parser_version"] == parser_version
                and row["chunker_version"] == current_chunker
            )
            if not already_chunked:
                await connection.execute(
                    "UPDATE document_versions SET status='processing',failure_code=NULL,"
                    "updated_at=now() WHERE id=:version",
                    {"version": payload.version_id},
                )
            metadata = dict(row)

        if already_chunked:
            from rag_platform.indexing.publisher import (
                make_qdrant_client,
                publish_chunked_version,
            )

            if index_client is None:
                index_client = make_qdrant_client(settings)
            await publish_chunked_version(
                context,
                document_id=payload.document_id,
                version_id=payload.version_id,
                settings=settings,
                client=index_client,
            )
            return

        profile = "standard" if context.attempt == 1 else "light"
        page_limit = (
            settings.guest_upload_pages_limit
            if metadata["kind"] == "guest"
            else settings.ingest_max_pages
        )
        started = time.perf_counter()
        try:
            result = await copy_and_run(
                store.open_stream(str(metadata["storage_key"])),
                expected_size=int(metadata["size_bytes"]),
                expected_sha256=bytes(metadata["sha256"]),
                page_limit=page_limit,
                profile=profile,
                settings=settings,
            )
        except IngestionFailure as exc:
            final = not exc.retryable or context.attempt >= MAX_ATTEMPTS
            async with context.tenant_transaction() as connection:
                await connection.execute(
                    "UPDATE document_versions SET status=:status,failure_code=:code,"
                    "updated_at=now() "
                    "WHERE id=:version",
                    {
                        "status": "failed" if final else "processing",
                        "code": exc.code if final else None,
                        "version": payload.version_id,
                    },
                )
            logger.info(
                "document_ingestion_finished",
                extra={
                    "version_id": str(payload.version_id),
                    "page_count": None,
                    "chunk_count": 0,
                    "profile": profile,
                    "parse_seconds": round(time.perf_counter() - started, 3),
                    "peak_memory_bytes": None,
                    "failure_code": exc.code,
                },
            )
            if exc.retryable:
                raise TransientJobError(exc.code) from exc
            raise PermanentJobError(exc.code) from exc

        record = {
            "tokenizer": result.tokenizer_name,
            "tokenizer_revision": result.tokenizer_revision,
            "max_tokens": result.chunk_max_tokens,
            "contextualized": "newline-separated section headings and text with special tokens",
            "repeat_table_header": True,
            "margin_line_rule": "exact line repeated on at least half of pages and in page margins",
            "rules_version": "1",
        }
        try:
            async with context.tenant_transaction() as connection:
                locked = (
                    (
                        await connection.execute(
                            """SELECT v.id,d.deleted_at FROM document_versions v
                           JOIN documents d ON d.id=v.document_id
                           WHERE v.id=:version AND v.document_id=:document
                           FOR UPDATE OF v,d""",
                            {"version": payload.version_id, "document": payload.document_id},
                        )
                    )
                    .mappings()
                    .one_or_none()
                )
                if locked is None or locked["deleted_at"] is not None:
                    return
                await connection.execute(
                    "DELETE FROM chunks WHERE version_id=:version",
                    {
                        "version": payload.version_id,
                    },
                )
                for index, chunk in enumerate(result.chunks):
                    await connection.execute(
                        """INSERT INTO chunks(
                               tenant_id,document_id,version_id,chunk_index,text,token_count,
                               page_start,page_end,section_path,kind)
                           VALUES (:tenant,:document,:version,:index,:text,:tokens,
                                   :start,:end,:path,:kind)""",
                        {
                            "tenant": context.tenant_id,
                            "document": payload.document_id,
                            "version": payload.version_id,
                            "index": index,
                            "text": chunk.text,
                            "tokens": chunk.token_count,
                            "start": chunk.page_start,
                            "end": chunk.page_end,
                            "path": chunk.section_path,
                            "kind": chunk.kind,
                        },
                    )
                await connection.execute(
                    """UPDATE document_versions SET status='chunked',failure_code=NULL,
                           parser_name=:parser,parser_version=:parser_version,parser_profile=:profile,
                           chunker_version=:chunker,chunker_config=CAST(:config AS jsonb),
                           page_count=:pages,chunk_count=:chunks,processed_at=now(),updated_at=now()
                       WHERE id=:version""",
                    {
                        "parser": result.parser_name,
                        "parser_version": result.parser_version,
                        "profile": result.parser_profile,
                        "chunker": result.chunker_version,
                        "config": json.dumps(record, separators=(",", ":")),
                        "pages": result.page_count,
                        "chunks": len(result.chunks),
                        "version": payload.version_id,
                    },
                )
        except IntegrityError:
            async with context.tenant_transaction() as connection:
                still_exists = await connection.execute(
                    """SELECT 1 FROM document_versions v JOIN documents d ON d.id=v.document_id
                       WHERE v.id=:version AND v.document_id=:document AND d.deleted_at IS NULL""",
                    {"version": payload.version_id, "document": payload.document_id},
                )
                if still_exists.scalar_one_or_none() is None:
                    return
            raise
        except DBAPIError:
            raise

        logger.info(
            "document_ingestion_finished",
            extra={
                "version_id": str(payload.version_id),
                "page_count": result.page_count,
                "chunk_count": len(result.chunks),
                "profile": profile,
                "parse_seconds": round(time.perf_counter() - started, 3),
                "peak_memory_bytes": result.peak_memory_bytes,
                "failure_code": None,
            },
        )
        from rag_platform.indexing.publisher import make_qdrant_client, publish_chunked_version

        if index_client is None:
            index_client = make_qdrant_client(settings)
        await publish_chunked_version(
            context,
            document_id=payload.document_id,
            version_id=payload.version_id,
            settings=settings,
            client=index_client,
        )

    async def ingest(context: JobContext, payload: IngestPayload) -> None:
        try:
            await ingest_once(context, payload)
        except (PermanentJobError, TransientJobError):
            raise
        except Exception as exc:
            if context.attempt < MAX_ATTEMPTS:
                raise
            async with context.tenant_transaction() as connection:
                await connection.execute(
                    "UPDATE document_versions SET status='failed',failure_code='parse_failed',"
                    "updated_at=now() WHERE id=:version",
                    {"version": payload.version_id},
                )
            logger.info(
                "document_ingestion_finished",
                extra={
                    "version_id": str(payload.version_id),
                    "page_count": None,
                    "chunk_count": 0,
                    "profile": "light" if context.attempt > 1 else "standard",
                    "parse_seconds": None,
                    "peak_memory_bytes": None,
                    "failure_code": "parse_failed",
                },
            )
            raise PermanentJobError("parse_failed") from exc

    registry.register(
        "document.ingest",
        JobDefinition(
            IngestPayload,
            timeout_seconds=JOB_TIMEOUT_SECONDS,
            max_attempts=MAX_ATTEMPTS,
            handler=cast(JobHandler, ingest),
        ),
    )
