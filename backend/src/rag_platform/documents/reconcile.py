from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy.ext.asyncio import AsyncEngine

from rag_platform.db.transactions import system_transaction
from rag_platform.storage.base import BlobStore


async def reconcile_blobs(
    engine: AsyncEngine,
    store: BlobStore,
    *,
    now: datetime | None = None,
    grace_seconds: int = 86400,
    deletion_ceiling: int = 100,
    listing_sweep: bool = True,
) -> dict[str, Any]:
    if grace_seconds <= 0 or deletion_ceiling <= 0:
        raise ValueError("Reconciliation settings must be positive.")
    instant = now or datetime.now(UTC)
    cutoff = instant - timedelta(seconds=grace_seconds)
    async with system_transaction(engine) as connection:
        rows = (
            await connection.execute(
                "SELECT storage_key FROM stored_blobs "
                "WHERE version_id IS NULL AND created_at<=:cutoff",
                {"cutoff": cutoff},
            )
        ).all()
        known_rows = (
            (await connection.execute("SELECT storage_key FROM stored_blobs")).scalars().all()
        )
    orphan_keys = [str(row[0]) for row in rows]
    known = set(str(key) for key in known_rows)
    objects = []
    if listing_sweep:
        token: str | None = None
        while True:
            page, token = await store.list(token)
            objects.extend(page)
            if token is None:
                break
    if listing_sweep and not known and objects:
        return {
            "registry_orphans_removed": 0,
            "listing_objects_removed": 0,
            "report_only": True,
            "ceiling_exceeded": False,
        }
    stale = [
        obj for obj in objects if obj.key not in known and obj.last_modified <= cutoff.timestamp()
    ]
    if len(stale) + len(orphan_keys) > deletion_ceiling:
        return {
            "registry_orphans_removed": 0,
            "listing_objects_removed": 0,
            "report_only": True,
            "ceiling_exceeded": True,
        }
    for key in orphan_keys:
        await store.delete(key)
        async with system_transaction(engine) as connection:
            await connection.execute(
                "DELETE FROM stored_blobs WHERE storage_key=:key AND version_id IS NULL",
                {"key": key},
            )
    for obj in stale:
        await store.delete(obj.key)
    return {
        "registry_orphans_removed": len(orphan_keys),
        "listing_objects_removed": len(stale),
        "report_only": False,
        "ceiling_exceeded": False,
    }
