from __future__ import annotations

import base64
import hashlib
import json
import logging
import re
import tempfile
import unicodedata
from datetime import datetime
from pathlib import Path
from typing import Annotated, Any, Literal
from urllib.parse import quote, unquote_to_bytes
from uuid import UUID

from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncEngine

from rag_platform.api.dependencies import (
    Principal,
    consume_quota,
    require_csrf,
    require_principal,
    resolve_tenant,
)
from rag_platform.core.config import Settings
from rag_platform.core.errors import ApiError
from rag_platform.core.limiting import SlidingWindowLimiter, enforce_limit
from rag_platform.db.transactions import system_transaction, tenant_transaction
from rag_platform.ingestion.contracts import IngestPayload
from rag_platform.jobs.enqueue import enqueue_job
from rag_platform.jobs.registry import JobRegistry
from rag_platform.jobs.wake import wake_worker
from rag_platform.storage.base import BlobStore
from rag_platform.storage.keys import new_storage_key

logger = logging.getLogger("rag_platform.documents")
PDF_SIGNATURE = b"%PDF-"
MAX_CURSOR_BYTES = 512
_BIDI = {"RLO", "LRO", "RLE", "LRE", "PDF", "RLI", "LRI", "FSI", "PDI"}


class DeletePayload(BaseModel):
    document_id: UUID


def sanitize_filename(raw: str | None) -> str:
    if not raw:
        return "document.pdf"
    try:
        decoded = unquote_to_bytes(raw).decode("utf-8", errors="strict")
    except (UnicodeDecodeError, ValueError):
        return "document.pdf"
    decoded = decoded.replace("\\", "/").rsplit("/", 1)[-1]
    cleaned = "".join(
        char
        for char in decoded
        if unicodedata.category(char)[0] != "C" and unicodedata.bidirectional(char) not in _BIDI
    )
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" .")[:255].strip()
    return cleaned or "document.pdf"


def _error(code: str, message: str, status: int) -> ApiError:
    return ApiError(code, message, status_code=status)


def _cursor_encode(created_at: datetime, document_id: UUID) -> str:
    raw = json.dumps([created_at.isoformat(), str(document_id)], separators=(",", ":")).encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def _cursor_decode(value: str) -> tuple[datetime, UUID]:
    if len(value) > MAX_CURSOR_BYTES:
        raise ValueError
    try:
        data = json.loads(base64.urlsafe_b64decode(value + "=" * (-len(value) % 4)))
        return datetime.fromisoformat(data[0]), UUID(data[1])
    except (ValueError, TypeError, IndexError, json.JSONDecodeError) as exc:
        raise ValueError from exc


async def _stream_upload(request: Request, path: Path, cap: int) -> tuple[int, bytes]:
    announced = request.headers.get("content-length")
    if announced:
        try:
            announced_size = int(announced)
            if announced_size < 0:
                raise ValueError
            if announced_size > cap:
                raise _error("payload_too_large", "The PDF exceeds the upload size limit.", 413)
        except ValueError:
            raise _error("invalid_file", "The PDF could not be validated.", 422) from None
    digest = hashlib.sha256()
    size = 0
    first = bytearray()
    with path.open("wb") as output:
        async for chunk in request.stream():
            size += len(chunk)
            if size > cap:
                raise _error("payload_too_large", "The PDF exceeds the upload size limit.", 413)
            if len(first) < len(PDF_SIGNATURE):
                first.extend(chunk[: len(PDF_SIGNATURE) - len(first)])
            digest.update(chunk)
            output.write(chunk)
    if not size or bytes(first) != PDF_SIGNATURE:
        raise _error("invalid_file", "The uploaded file is not a supported PDF.", 422)
    return size, digest.digest()


def create_document_router(
    settings: Settings,
    engine: AsyncEngine | None,
    store: BlobStore,
    registry: JobRegistry,
) -> APIRouter:
    router = APIRouter(prefix="/api/documents", tags=["documents"])

    def require_engine() -> AsyncEngine:
        if engine is None:
            raise _error("service_unavailable", "The service is temporarily unavailable.", 503)
        return engine

    async def upload(
        request: Request, principal: Principal, document_id: UUID | None
    ) -> dict[str, Any]:
        db = require_engine()
        if (
            request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
            != "application/pdf"
        ):
            raise _error("invalid_file", "The request must declare an application/pdf body.", 422)
        limiter: SlidingWindowLimiter = request.app.state.limiter
        enforce_limit(
            limiter,
            f"upload:{principal.session_id}",
            limit=settings.upload_rate_limit_per_minute,
        )
        tenant = await resolve_tenant(principal, "own", write=True, engine=db)
        cap = (
            settings.guest_upload_bytes_limit
            if principal.user_kind == "guest"
            else settings.registered_upload_bytes_limit
        )
        filename = sanitize_filename(request.headers.get("x-filename"))
        temporary_path: Path | None = None
        storage_key: str | None = None
        uploaded = False
        try:
            with tempfile.NamedTemporaryFile(
                prefix="rag-upload-", suffix=".tmp", delete=False
            ) as temp:
                temporary_path = Path(temp.name)
            size, sha256 = await _stream_upload(request, temporary_path, cap)
            async with tenant_transaction(db, tenant.tenant_id, principal.user_id) as conn:
                if document_id is None:
                    duplicate = await conn.execute(
                        """SELECT d.id, d.title, d.created_at, v.id AS version_id,
                                  v.version_number, v.status, v.size_bytes,
                                  v.created_at AS version_created_at
                           FROM documents d JOIN document_versions v ON v.document_id=d.id
                           WHERE d.tenant_id=:tenant AND d.deleted_at IS NULL AND v.sha256=:sha
                           ORDER BY v.created_at DESC LIMIT 1""",
                        {"tenant": tenant.tenant_id, "sha": sha256},
                    )
                    row = duplicate.mappings().one_or_none()
                    if row is not None:
                        return {
                            "document": {
                                "id": str(row["id"]),
                                "title": row["title"],
                                "created_at": row["created_at"].isoformat(),
                            },
                            "version": {
                                "id": str(row["version_id"]),
                                "number": row["version_number"],
                                "status": row["status"],
                                "size_bytes": row["size_bytes"],
                                "created_at": row["version_created_at"].isoformat(),
                            },
                            "duplicate": True,
                        }
                    counts = await conn.execute(
                        """SELECT count(DISTINCT d.id) AS docs,
                                  coalesce(sum(v.size_bytes),0) AS bytes
                           FROM documents d LEFT JOIN document_versions v ON v.document_id=d.id
                           WHERE d.tenant_id=:tenant AND d.deleted_at IS NULL""",
                        {"tenant": tenant.tenant_id},
                    )
                    usage = counts.mappings().one()
                    doc_cap = (
                        settings.guest_upload_limit
                        if principal.user_kind == "guest"
                        else settings.workspace_document_limit
                    )
                    byte_cap = (
                        settings.guest_upload_bytes_limit * settings.guest_upload_limit
                        if principal.user_kind == "guest"
                        else settings.workspace_stored_bytes_limit
                    )
                    if usage["docs"] >= doc_cap or usage["bytes"] + size > byte_cap:
                        raise _error(
                            "quota_exceeded", "The workspace upload limit was reached.", 429
                        )
                else:
                    exists = await conn.execute(
                        "SELECT id FROM documents WHERE id=:id AND deleted_at IS NULL",
                        {"id": document_id},
                    )
                    if exists.scalar_one_or_none() is None:
                        raise _error("not_found", "The requested resource was not found.", 404)

            daily_limit = (
                settings.guest_upload_limit
                if principal.user_kind == "guest"
                else settings.user_uploads_per_day
            )
            if not await consume_quota(
                db, f"user:{principal.user_id}", "document_uploads", daily_limit
            ):
                raise _error("quota_exceeded", "The daily upload limit was reached.", 429)
            if not await consume_quota(
                db,
                "global",
                "document_upload_bytes",
                settings.global_upload_bytes_per_day,
                amount=size,
            ):
                raise _error("quota_exceeded", "The daily upload limit was reached.", 429)

            storage_key = new_storage_key()
            async with system_transaction(db) as conn:
                await conn.execute(
                    "INSERT INTO stored_blobs(storage_key,size_bytes) VALUES (:key,:size)",
                    {"key": storage_key, "size": size},
                )
            try:
                await store.put(storage_key, temporary_path, size)
                uploaded = True
                async with tenant_transaction(db, tenant.tenant_id, principal.user_id) as conn:
                    if document_id is None:
                        result = await conn.execute(
                            """INSERT INTO documents(tenant_id,title,created_by)
                               VALUES (:tenant,:title,:user) RETURNING id,created_at""",
                            {
                                "tenant": tenant.tenant_id,
                                "title": filename,
                                "user": principal.user_id,
                            },
                        )
                        document = result.mappings().one()
                        document_id = document["id"]
                        version_number = 1
                    else:
                        document = (
                            (
                                await conn.execute(
                                    "SELECT id,title,created_at FROM documents "
                                    "WHERE id=:id AND deleted_at IS NULL",
                                    {"id": document_id},
                                )
                            )
                            .mappings()
                            .one()
                        )
                        version_number = int(
                            (
                                await conn.execute(
                                    """SELECT coalesce(max(version_number),0)+1
                                       FROM document_versions WHERE document_id=:id""",
                                    {"id": document_id},
                                )
                            ).scalar_one()
                        )
                    version = (
                        (
                            await conn.execute(
                                """INSERT INTO document_versions(
                                   tenant_id,document_id,version_number,size_bytes,sha256,storage_key)
                           VALUES (:tenant,:document,:number,:size,:sha,:key)
                           RETURNING id,version_number,status,size_bytes,created_at""",
                                {
                                    "tenant": tenant.tenant_id,
                                    "document": document_id,
                                    "number": version_number,
                                    "size": size,
                                    "sha": sha256,
                                    "key": storage_key,
                                },
                            )
                        )
                        .mappings()
                        .one()
                    )
                    await enqueue_job(
                        conn,
                        tenant.tenant_id,
                        "document.ingest",
                        IngestPayload(document_id=document_id, version_id=version["id"]),
                        dedupe_key=str(version["id"]),
                        registry=registry,
                    )
                async with system_transaction(db) as conn:
                    await conn.execute(
                        "UPDATE stored_blobs SET version_id=:version WHERE storage_key=:key",
                        {"version": version["id"], "key": storage_key},
                    )
            except Exception:
                if uploaded:
                    try:
                        await store.delete(storage_key)
                    except Exception:
                        logger.warning("document_blob_cleanup_failed")
                raise
            await wake_worker(settings.worker_wake_address)
            logger.info(
                "document_version_uploaded",
                extra={
                    "document_id": str(document_id),
                    "version_id": str(version["id"]),
                    "size_bytes": size,
                },
            )
            return {
                "document": {
                    "id": str(document_id),
                    "title": document["title"] if version_number != 1 else filename,
                    "created_at": document["created_at"].isoformat(),
                },
                "version": {
                    "id": str(version["id"]),
                    "number": version["version_number"],
                    "status": version["status"],
                    "size_bytes": version["size_bytes"],
                    "created_at": version["created_at"].isoformat(),
                },
                "duplicate": False,
            }
        finally:
            if temporary_path is not None:
                temporary_path.unlink(missing_ok=True)

    @router.post("", status_code=201)
    async def upload_document(
        request: Request, principal: Annotated[Principal, Depends(require_csrf)]
    ) -> Any:
        result = await upload(request, principal, None)
        from fastapi.responses import JSONResponse

        return JSONResponse(result, status_code=200 if result["duplicate"] else 201)

    @router.post("/{document_id}/versions", status_code=201)
    async def upload_version(
        document_id: UUID,
        request: Request,
        principal: Annotated[Principal, Depends(require_csrf)],
    ) -> dict[str, Any]:
        result = await upload(request, principal, document_id)
        return result

    @router.get("")
    async def list_documents(
        principal: Annotated[Principal, Depends(require_principal)],
        scope: Literal["own", "demo"] = "own",
        limit: int = 50,
        cursor: str | None = None,
    ) -> dict[str, Any]:
        if scope not in {"own", "demo"} or not 1 <= limit <= 50:
            raise _error("validation_error", "The request contains invalid fields.", 422)
        db = require_engine()
        tenant = await resolve_tenant(principal, scope, engine=db)
        params: dict[str, Any] = {"tenant": tenant.tenant_id, "limit": limit + 1}
        predicate = "d.tenant_id=:tenant AND d.deleted_at IS NULL"
        if cursor:
            try:
                created, doc_id = _cursor_decode(cursor)
            except ValueError:
                raise _error("validation_error", "The cursor is invalid.", 422) from None
            predicate += " AND (d.created_at,d.id)<(:created,:id)"
            params.update({"created": created, "id": doc_id})
        async with tenant_transaction(db, tenant.tenant_id, principal.user_id) as conn:
            rows = (
                (
                    await conn.execute(
                        f"""SELECT d.id,d.title,d.created_at,d.updated_at,
                           v.id AS version_id,v.version_number,v.status,v.size_bytes,
                           v.created_at AS version_created_at
                    FROM documents d LEFT JOIN LATERAL (
                       SELECT * FROM document_versions WHERE document_id=d.id
                       ORDER BY version_number DESC LIMIT 1
                    ) v ON true WHERE {predicate} """
                        "ORDER BY d.created_at DESC,d.id DESC LIMIT :limit",
                        params,
                    )
                )
                .mappings()
                .all()
            )
        has_more = len(rows) > limit
        rows = rows[:limit]
        items = [
            {
                "id": str(row["id"]),
                "title": row["title"],
                "created_at": row["created_at"].isoformat(),
                "updated_at": row["updated_at"].isoformat(),
                "latest_version": None
                if row["version_id"] is None
                else {
                    "id": str(row["version_id"]),
                    "number": row["version_number"],
                    "status": row["status"],
                    "size_bytes": row["size_bytes"],
                    "created_at": row["version_created_at"].isoformat(),
                },
            }
            for row in rows
        ]
        next_cursor = (
            _cursor_encode(rows[-1]["created_at"], rows[-1]["id"]) if has_more and rows else None
        )
        return {"items": items, "next_cursor": next_cursor}

    @router.get("/{document_id}")
    async def get_document(
        document_id: UUID,
        principal: Annotated[Principal, Depends(require_principal)],
        scope: Literal["own", "demo"] = "own",
    ) -> dict[str, Any]:
        if scope not in {"own", "demo"}:
            raise _error("validation_error", "The request contains invalid fields.", 422)
        db = require_engine()
        tenant = await resolve_tenant(principal, scope, engine=db)
        async with tenant_transaction(db, tenant.tenant_id, principal.user_id) as conn:
            result = await conn.execute(
                """SELECT d.id,d.title,d.created_at,d.updated_at,
                          v.id AS version_id,v.version_number,
                          v.status,v.size_bytes,v.created_at AS version_created_at
                   FROM documents d LEFT JOIN document_versions v ON v.document_id=d.id
                   WHERE d.id=:id AND d.tenant_id=:tenant AND d.deleted_at IS NULL
                   ORDER BY v.version_number""",
                {"id": document_id, "tenant": tenant.tenant_id},
            )
            rows = result.mappings().all()
        if not rows:
            raise _error("not_found", "The requested resource was not found.", 404)
        first = rows[0]
        return {
            "id": str(first["id"]),
            "title": first["title"],
            "created_at": first["created_at"].isoformat(),
            "updated_at": first["updated_at"].isoformat(),
            "versions": [
                {
                    "id": str(row["version_id"]),
                    "number": row["version_number"],
                    "status": row["status"],
                    "size_bytes": row["size_bytes"],
                    "created_at": row["version_created_at"].isoformat(),
                }
                for row in rows
                if row["version_id"] is not None
            ],
        }

    @router.get("/{document_id}/file")
    async def download_document(
        document_id: UUID,
        principal: Annotated[Principal, Depends(require_principal)],
        version_id: UUID | None = None,
        scope: Literal["own", "demo"] = "own",
    ) -> StreamingResponse:
        if scope not in {"own", "demo"}:
            raise _error("validation_error", "The request contains invalid fields.", 422)
        db = require_engine()
        tenant = await resolve_tenant(principal, scope, engine=db)
        async with tenant_transaction(db, tenant.tenant_id, principal.user_id) as conn:
            query = (
                "SELECT d.title,v.storage_key FROM documents d "
                "JOIN document_versions v ON v.document_id=d.id "
                "WHERE d.id=:id AND d.tenant_id=:tenant AND d.deleted_at IS NULL"
            )
            params: dict[str, Any] = {"id": document_id, "tenant": tenant.tenant_id}
            if version_id:
                query += " AND v.id=:version"
                params["version"] = version_id
            else:
                query += " ORDER BY v.version_number DESC LIMIT 1"
            row = (await conn.execute(query, params)).mappings().one_or_none()
        if row is None:
            raise _error("not_found", "The requested resource was not found.", 404)
        encoded = quote(row["title"], safe="")
        headers = {
            "Content-Disposition": f"inline; filename*=UTF-8''{encoded}",
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "private, no-store",
            "Content-Security-Policy": "default-src 'none'; sandbox",
        }
        return StreamingResponse(
            store.open_stream(row["storage_key"]), media_type="application/pdf", headers=headers
        )

    @router.delete("/{document_id}", status_code=202)
    async def delete_document(
        document_id: UUID, principal: Annotated[Principal, Depends(require_csrf)]
    ) -> dict[str, str]:
        db = require_engine()
        tenant = await resolve_tenant(principal, "own", write=True, engine=db)
        async with tenant_transaction(db, tenant.tenant_id, principal.user_id) as conn:
            updated = await conn.execute(
                "UPDATE documents SET deleted_at=now(),updated_at=now() "
                "WHERE id=:id AND deleted_at IS NULL RETURNING id",
                {"id": document_id},
            )
            if updated.scalar_one_or_none() is None:
                raise _error("not_found", "The requested resource was not found.", 404)
            await enqueue_job(
                conn,
                tenant.tenant_id,
                "document.delete",
                DeletePayload(document_id=document_id),
                dedupe_key=str(document_id),
                registry=registry,
            )
        await wake_worker(settings.worker_wake_address)
        return {"status": "accepted"}

    return router
