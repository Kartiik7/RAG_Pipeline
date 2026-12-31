from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path
from uuid import UUID

from qdrant_client import QdrantClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from rag_platform.core.config import Settings, WorkerSettings
from rag_platform.db.engine import create_database_engine
from rag_platform.db.transactions import system_transaction, tenant_transaction, user_transaction
from rag_platform.indexing.embeddings import load_embedder
from rag_platform.indexing.index import (
    collection_name,
    count_version,
    ensure_collection,
    set_version_searchable,
    switch_alias,
    upsert_chunks,
    verify_server_capability,
)

DEMO_WORKSPACE_ID = UUID("f2f087d5-3460-45dd-a1fd-04f6d8da12a2")


async def rebuild(*, dry_run: bool, target: str | None, switch: bool) -> dict[str, int]:
    settings = Settings()
    worker_settings = WorkerSettings()
    engine = create_database_engine(settings)
    if engine is None:
        raise RuntimeError("DATABASE_URL is required.")
    target_collection = target or f"{collection_name(worker_settings.embedding_model)}-rebuild"
    users: list[UUID]
    async with system_transaction(engine) as connection:
        user_result = await connection.execute("SELECT id FROM users")
        users = [UUID(str(value)) for value in user_result.scalars()]
    tenants: set[UUID] = {DEMO_WORKSPACE_ID}
    for user_id in users:
        async with user_transaction(engine, user_id) as connection:
            ids = (
                (
                    await connection.execute(
                        "SELECT id FROM workspaces WHERE kind <> 'demo' ORDER BY id"
                    )
                )
                .scalars()
                .all()
            )
            tenants.update(UUID(str(value)) for value in ids)

    work: dict[UUID, list[tuple[UUID, UUID, int]]] = {}
    version_count = chunk_count = 0
    for tenant_id in sorted(tenants, key=str):
        async with tenant_transaction(engine, tenant_id) as connection:
            rows = (
                (
                    await connection.execute(
                        "SELECT v.id,v.document_id,(SELECT count(*) FROM chunks c "
                        "WHERE c.version_id=v.id AND c.tenant_id=v.tenant_id) AS chunk_count "
                        "FROM document_versions v "
                        "WHERE tenant_id=:tenant AND status='ready' ORDER BY id",
                        {"tenant": tenant_id},
                    )
                )
                .mappings()
                .all()
            )
            versions: list[tuple[UUID, UUID, int]] = []
            for row in rows:
                versions.append(
                    (
                        UUID(str(row["id"])),
                        UUID(str(row["document_id"])),
                        int(str(row["chunk_count"])),
                    )
                )
                version_count += 1
                chunk_count += int(str(row["chunk_count"]))
        work[tenant_id] = versions

    totals = {
        "users": len(users),
        "tenants": len(tenants),
        "versions": version_count,
        "chunks": chunk_count,
    }
    if dry_run:
        await engine.dispose()
        return totals

    embedder = load_embedder(worker_settings)
    client = QdrantClient(
        url=worker_settings.qdrant_url,
        api_key=(
            worker_settings.qdrant_api_key.get_secret_value()
            if worker_settings.qdrant_api_key
            else None
        ),
        timeout=worker_settings.qdrant_timeout_seconds,
    )
    await asyncio.to_thread(verify_server_capability, client)
    await asyncio.to_thread(
        ensure_collection,
        client,
        name=target_collection,
        alias=None,
        dimension=embedder.dimension,
        timeout=worker_settings.qdrant_timeout_seconds,
    )
    try:
        for tenant_id, versions in work.items():
            for version_id, document_id, expected_chunks in versions:
                async with tenant_transaction(engine, tenant_id) as connection:
                    chunks = (
                        (
                            await connection.execute(
                                "SELECT id,chunk_index,text FROM chunks "
                                "WHERE tenant_id=:tenant AND version_id=:version "
                                "ORDER BY chunk_index",
                                {"tenant": tenant_id, "version": version_id},
                            )
                        )
                        .mappings()
                        .all()
                    )
                if len(chunks) != expected_chunks:
                    raise RuntimeError("Rebuild chunk count changed during enumeration.")
                if not chunks:
                    continue
                texts = [str(chunk["text"]) for chunk in chunks]
                vectors = await asyncio.to_thread(embedder.embed, texts)
                await asyncio.to_thread(
                    upsert_chunks,
                    client,
                    collection=target_collection,
                    tenant_id=tenant_id,
                    document_id=document_id,
                    version_id=version_id,
                    chunk_ids=[UUID(str(chunk["id"])) for chunk in chunks],
                    chunk_indexes=[int(str(chunk["chunk_index"])) for chunk in chunks],
                    texts=texts,
                    embeddings=vectors,
                    batch_size=worker_settings.index_upsert_batch,
                    timeout=worker_settings.qdrant_timeout_seconds,
                )
                count = await asyncio.to_thread(
                    count_version, client, target_collection, tenant_id, version_id
                )
                if count != len(chunks):
                    raise RuntimeError("Rebuild version count verification failed.")
                await asyncio.to_thread(
                    set_version_searchable,
                    client,
                    target_collection,
                    tenant_id,
                    version_id,
                    True,
                )
        if switch:
            await asyncio.to_thread(
                switch_alias,
                client,
                worker_settings.qdrant_collection_alias,
                target_collection,
                timeout=worker_settings.qdrant_timeout_seconds,
            )
    finally:
        client.close()
        await engine.dispose()
    return totals


def _event_loop_factory() -> asyncio.AbstractEventLoop:
    if sys.platform == "win32":
        return asyncio.SelectorEventLoop()
    return asyncio.new_event_loop()


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Rebuild a Qdrant index from tenant-scoped PostgreSQL chunks."
    )
    parser.add_argument(
        "--dry-run", action="store_true", help="Count eligible records without writes."
    )
    parser.add_argument("--collection", help="Physical target collection name.")
    parser.add_argument(
        "--switch-alias", action="store_true", help="Switch chunks_active after verification."
    )
    args = parser.parse_args()
    totals = asyncio.run(
        rebuild(dry_run=args.dry_run, target=args.collection, switch=args.switch_alias),
        loop_factory=_event_loop_factory,
    )
    print(", ".join(f"{key}={value}" for key, value in totals.items()))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
